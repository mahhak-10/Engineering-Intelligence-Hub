"""Regression contract for per-answer applied-scope persistence and history."""

import json

import pytest
from pydantic import ValidationError

from backend import db, history, main


CONVERSATION_ID = "00000000-0000-0000-0000-000000000001"
SOURCE = {
    "id": "chunk-1",
    "score": 0.7,
    "score_metadata": {
        "retrieval_mode": "hybrid",
        "value": 0.7,
        "metric": "cosine_similarity",
        "ranking_metric": "reciprocal_rank_fusion",
        "ranking_value": 0.032,
    },
}


class CaptureConnection:
    def __init__(self):
        self.executions = []
        self.closed = False
        self.commits = 0

    def cursor(self):
        return CaptureCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True


class CaptureCursor:
    rowcount = 1

    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, params=None):
        self.connection.executions.append((query, params))

    def close(self):
        pass


def assistant_metadata(connection):
    inserts = [
        params for query, params in connection.executions
        if "'assistant'" in query and "%s::jsonb" in query
    ]
    assert inserts, "save_exchange did not serialize an assistant metadata payload"
    return json.loads(inserts[-1][2])


def persist(connection, *, filters, answer="Saved answer", sources=None,
            citations=None, mode="hybrid", insufficient=False, latency=17):
    """Exercise the real JSON serialization and SQL persistence boundary."""
    return history.save_exchange(
        CONVERSATION_ID,
        "Question",
        answer,
        [1] if citations is None else citations,
        [SOURCE] if sources is None else sources,
        latency,
        mode,
        insufficient,
        filters=filters,
    )


@pytest.mark.parametrize("filters", [
    {"repo": "axios"},
    {"doc_type": "code"},
    {"source_path": "Src/HTTP Client/Keep_Case.ts"},
    {"repo": "axios", "doc_type": "code", "source_path": "Src/HTTP Client/Keep_Case.ts"},
    {},
])
def test_save_exchange_persists_known_scope_without_changing_answer_metadata(monkeypatch, filters):
    connection = CaptureConnection()
    monkeypatch.setattr(history, "get_connection", lambda: connection)

    persist(connection, filters=filters)

    metadata = assistant_metadata(connection)
    assert metadata["filters"] == filters
    assert metadata["indices"] == [1]
    assert metadata["sources"] == [SOURCE]
    assert metadata["retrieval_mode"] == "hybrid"
    assert metadata["insufficient_evidence"] is False
    assert connection.commits == 1
    assert connection.closed


def test_save_exchange_fallback_without_latency_column_preserves_scope(monkeypatch):
    class MissingLatency(RuntimeError):
        sqlstate = "42703"

    connection = CaptureConnection()
    original_execute = CaptureCursor.execute

    def execute(cursor, query, params=None):
        if "latency_ms" in query and "'assistant'" in query and "%s::jsonb" in query:
            raise MissingLatency("column missing")
        original_execute(cursor, query, params)

    monkeypatch.setattr(CaptureCursor, "execute", execute)
    monkeypatch.setattr(history, "get_connection", lambda: connection)

    persist(connection, filters={"repo": "axios"})

    metadata = assistant_metadata(connection)
    assert metadata["filters"] == {"repo": "axios"}
    assert metadata["latency_ms"] == 17
    assert metadata["sources"] == [SOURCE]
    assert metadata["retrieval_mode"] == "hybrid"
    assert metadata["insufficient_evidence"] is False


def test_each_assistant_exchange_keeps_its_own_scoped_or_unfiltered_state(monkeypatch):
    connection = CaptureConnection()
    monkeypatch.setattr(history, "get_connection", lambda: connection)

    persist(connection, filters={"repo": "axios"})
    persist(connection, filters={})
    persist(connection, filters={"source_path": "lib/a b.ts"})

    rows = [
        json.loads(params[2]) for query, params in connection.executions
        if "'assistant'" in query and "%s::jsonb" in query
    ]
    assert [row["filters"] for row in rows] == [
        {"repo": "axios"}, {}, {"source_path": "lib/a b.ts"},
    ]


def test_history_endpoint_returns_jsonb_scope_and_legacy_unknown_unchanged(monkeypatch):
    scoped = {"indices": [1], "sources": [SOURCE], "retrieval_mode": "hybrid",
              "insufficient_evidence": True,
              "filters": {"repo": "axios", "source_path": "Src/A B.ts"}}
    unfiltered = {"indices": [], "sources": [], "filters": {}}
    legacy = {"indices": [], "sources": []}

    class Cursor:
        description = [(name,) for name in ("id", "role", "content", "citations", "latency_ms", "created_at")]

        def execute(self, *_args):
            pass

        def fetchall(self):
            return [
                (1, "assistant", "scoped", scoped, 1, None),
                (2, "assistant", "unfiltered", unfiltered, 2, None),
                (3, "assistant", "legacy", legacy, 3, None),
            ]

        def close(self):
            pass

    class Connection:
        def cursor(self):
            return Cursor()

        def close(self):
            pass

    monkeypatch.setattr(db, "get_connection", lambda: Connection())
    result = main.conversation_messages(CONVERSATION_ID)
    messages = result["messages"]
    assert [message["content"] for message in messages] == ["scoped", "unfiltered", "legacy"]
    assert messages[0]["citations"]["filters"] == scoped["filters"]
    assert messages[0]["citations"]["sources"] == [SOURCE]
    assert messages[0]["citations"]["retrieval_mode"] == "hybrid"
    assert messages[0]["citations"]["insufficient_evidence"] is True
    assert messages[1]["citations"]["filters"] == {}
    assert "filters" not in messages[2]["citations"]


def test_actual_saved_jsonb_payload_roundtrips_through_history_endpoint(monkeypatch):
    connection = CaptureConnection()
    monkeypatch.setattr(history, "get_connection", lambda: connection)
    scope = {"repo": "Axios", "source_path": "Src/A B%_\\C.ts"}
    persist(connection, filters=scope, insufficient=True)
    saved_payload = assistant_metadata(connection)

    class Cursor:
        description = [(name,) for name in ("id", "role", "content", "citations", "latency_ms", "created_at")]

        def execute(self, *_args):
            pass

        def fetchall(self):
            return [(1, "assistant", "Saved answer", saved_payload, 17, None)]

        def close(self):
            pass

    class HistoryConnection:
        def cursor(self):
            return Cursor()

        def close(self):
            pass

    monkeypatch.setattr(db, "get_connection", lambda: HistoryConnection())
    result = main.conversation_messages(CONVERSATION_ID)
    stored = result["messages"][0]
    assert stored["content"] == "Saved answer"
    assert stored["citations"]["filters"] == scope
    assert stored["citations"]["indices"] == [1]
    assert stored["citations"]["sources"] == [SOURCE]
    assert stored["citations"]["retrieval_mode"] == "hybrid"
    assert stored["citations"]["insufficient_evidence"] is True


def test_malformed_historical_filter_metadata_remains_readable_and_unknown(monkeypatch):
    malformed = {"indices": [1], "sources": [SOURCE], "filters": ["axios"]}

    class Cursor:
        description = [(name,) for name in ("id", "role", "content", "citations", "latency_ms", "created_at")]

        def execute(self, *_args):
            pass

        def fetchall(self):
            return [(1, "assistant", "answer", malformed, 3, None)]

        def close(self):
            pass

    class Connection:
        def cursor(self):
            return Cursor()

        def close(self):
            pass

    monkeypatch.setattr(db, "get_connection", lambda: Connection())
    response = main.conversation_messages(CONVERSATION_ID)
    assert response["messages"][0]["content"] == "answer"
    assert response["messages"][0]["citations"]["filters"] == ["axios"]
    assert response["messages"][0]["citations"]["sources"] == [SOURCE]


@pytest.mark.parametrize("filters", [
    {"repo": "axios"},
    {"doc_type": "code"},
    {"source_path": "lib/a.py"},
    {"repo": "axios", "doc_type": "code", "source_path": "lib/a.py"},
    {},
])
def test_normal_chat_persists_filters_used_for_that_answer(monkeypatch, filters):
    monkeypatch.setenv("CHAT_ABSTENTION_ENABLED", "false")
    monkeypatch.setenv("EIH_TEST_STUB_LLM", "1")
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *_args, **_kwargs: [{
        "chunk_id": "chunk-1", "source_path": "lib/a.py", "repo": "axios",
        "doc_type": "code", "similarity": 0.9, "text": "evidence",
    }])
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: CONVERSATION_ID)
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    saved = []
    original_save = history.save_exchange

    def save(*args, **kwargs):
        saved.append((args, kwargs))
        return original_save(*args, **kwargs)

    connection = CaptureConnection()
    monkeypatch.setattr(history, "get_connection", lambda: connection)
    monkeypatch.setattr(main.history_store, "save_exchange", save)
    result = main.chat(main.ChatRequest(question="Question", filters=filters))

    assert result["config"]["filters"] == filters
    args, kwargs = saved[0]
    assert kwargs.get("filters") == filters
    assert assistant_metadata(connection)["filters"] == filters


def test_followup_rewrite_does_not_change_scope_captured_for_answer(monkeypatch):
    filters = {"repo": "axios", "source_path": "lib/adapter.ts"}
    monkeypatch.setenv("CHAT_ABSTENTION_ENABLED", "false")
    monkeypatch.setenv("EIH_TEST_STUB_LLM", "1")
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: CONVERSATION_ID)
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [{"role": "user", "content": "Prior question"}])
    monkeypatch.setattr(main, "rewrite_followup", lambda *_args: "Standalone rewritten question")
    searched = []
    monkeypatch.setattr(main, "search_chunks", lambda query, *_args, **kwargs: (
        searched.append((query, kwargs.get("filters"))) or [{
            "chunk_id": "chunk-1", "source_path": "lib/adapter.ts", "repo": "axios",
            "doc_type": "code", "similarity": 0.9, "text": "evidence",
        }]
    ))
    connection = CaptureConnection()
    monkeypatch.setattr(history, "get_connection", lambda: connection)
    saved = []
    original_save = main.history_store.save_exchange

    def save(*args, **kwargs):
        saved.append((args, kwargs))
        return original_save(*args, **kwargs)

    monkeypatch.setattr(main.history_store, "save_exchange", save)
    result = main.chat(main.ChatRequest(question="What about this?", filters=filters))

    assert searched == [("Standalone rewritten question", filters)]
    assert result["config"]["filters"] == filters
    assert saved[0][1].get("filters") == filters
    assert assistant_metadata(connection)["filters"] == filters


@pytest.mark.anyio
@pytest.mark.parametrize("filters", [
    {"repo": "axios"},
    {"doc_type": "code"},
    {"source_path": "lib/a.py"},
    {"repo": "axios", "doc_type": "code", "source_path": "lib/a.py"},
    {},
])
async def test_stream_chat_persists_filters_used_for_that_answer(monkeypatch, filters):
    monkeypatch.setenv("CHAT_ABSTENTION_ENABLED", "false")
    monkeypatch.setenv("EIH_TEST_STUB_LLM", "1")
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *_args, **_kwargs: [{
        "chunk_id": "chunk-1", "source_path": "lib/a.py", "repo": "axios",
        "doc_type": "code", "similarity": 0.9, "text": "evidence",
    }])
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: CONVERSATION_ID)
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    connection = CaptureConnection()
    monkeypatch.setattr(history, "get_connection", lambda: connection)

    response = await main.chat_stream(main.ChatRequest(question="Question", filters=filters))
    events = [chunk async for chunk in response.body_iterator]
    final = json.loads(next(event.removeprefix("event: final\ndata: ").strip() for event in events if event.startswith("event: final")))

    assert final["config"]["filters"] == filters
    assert assistant_metadata(connection)["filters"] == filters


@pytest.mark.anyio
async def test_scoped_no_hit_history_keeps_original_scope_and_evidence_status(monkeypatch):
    filters = {"repo": "missing-repo", "source_path": "Exact/Path.ts"}
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: CONVERSATION_ID)
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    connection = CaptureConnection()
    monkeypatch.setattr(history, "get_connection", lambda: connection)

    result = main.chat(main.ChatRequest(question="No evidence?", filters=filters))

    assert result["insufficient_evidence"] is True
    assert result["sources"] == []
    assert result["citations"] == []
    assert result["config"]["filters"] == filters
    metadata = assistant_metadata(connection)
    assert metadata["filters"] == filters
    assert metadata["insufficient_evidence"] is True
    assert metadata["sources"] == []
    assert metadata["indices"] == []


@pytest.mark.anyio
async def test_stream_scoped_no_hit_persists_scope_without_answer_generation(monkeypatch):
    filters = {"repo": "missing-repo"}
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: CONVERSATION_ID)
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    answer_generation_calls = []
    monkeypatch.setattr(main, "get_llm_client", lambda: answer_generation_calls.append("answer"))
    connection = CaptureConnection()
    monkeypatch.setattr(history, "get_connection", lambda: connection)

    response = await main.chat_stream(main.ChatRequest(question="No matching evidence?", filters=filters))
    events = [chunk async for chunk in response.body_iterator]
    final = json.loads(next(event.removeprefix("event: final\ndata: ").strip() for event in events if event.startswith("event: final")))

    assert final["insufficient_evidence"] is True
    assert final["sources"] == []
    assert final["citations"] == []
    assert final["config"]["filters"] == filters
    assert answer_generation_calls == []
    assert assistant_metadata(connection)["filters"] == filters


@pytest.mark.anyio
async def test_interrupted_scoped_stream_does_not_persist_partial_exchange(monkeypatch):
    from backend.chat import LLMError

    class Provider:
        model_name = "offline-test-model"

        async def stream_complete(self, _messages):
            yield '{"answer":"partial answer'
            raise LLMError("mocked interruption")

    filters = {"source_path": "Exact/Path.ts"}
    monkeypatch.setenv("EIH_TEST_STUB_LLM", "0")
    monkeypatch.setenv("CHAT_ABSTENTION_ENABLED", "false")
    monkeypatch.setenv("LLM_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "offline-test-model")
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *_args, **_kwargs: [{
        "chunk_id": "chunk-1", "source_path": "Exact/Path.ts", "doc_type": "code",
        "repo": "fixture", "similarity": 0.95, "text": "Supported fact.",
    }])
    monkeypatch.setattr(main, "get_llm_client", lambda: Provider())
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: CONVERSATION_ID)
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    saved = []
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: saved.append((args, kwargs)))

    response = await main.chat_stream(main.ChatRequest(question="Question?", filters=filters))
    events = [chunk async for chunk in response.body_iterator]

    assert any(event.startswith("event: error") for event in events)
    assert not any(event.startswith("event: final") for event in events)
    assert saved == []


def test_invalid_scope_request_does_not_create_conversation_or_scope_metadata(monkeypatch):
    called = []
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: called.append("conversation"))
    with pytest.raises(ValidationError):
        main.ChatRequest(question="Question", filters={"repo": "   "})
    assert called == []

