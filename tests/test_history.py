import json

from backend import db, main
from backend.history import save_exchange


class FakeConnection:
    def __init__(self, fail_latency_insert=False):
        self.fail_latency_insert = fail_latency_insert
        self.executions = []
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        pass

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.rowcount = 0

    def execute(self, query, params=None):
        if "latency_ms" in query and self.connection.fail_latency_insert:
            self.connection.fail_latency_insert = False
            raise RuntimeError("column latency_ms does not exist")
        self.connection.executions.append((query, params))

    def close(self):
        pass


def assistant_payload(connection):
    inserts = [(query, params) for query, params in connection.executions if "'assistant'" in query]
    return json.loads(inserts[-1][1][2])


def test_save_exchange_stores_mode_with_existing_citations_and_sources(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr("backend.history.get_connection", lambda: connection)
    sources = [{"id": "chunk-1", "score": 0.91, "path": "src/a.py"}]

    save_exchange("conversation", "question", "answer", [1], sources, 12, "keyword_or", True)

    assert assistant_payload(connection) == {
        "indices": [1], "sources": sources, "retrieval_mode": "keyword_or",
        "insufficient_evidence": True,
    }
    assistant_insert = next(params for query, params in connection.executions if "'assistant'" in query)
    assert assistant_insert[3] == 12


def test_save_exchange_fallback_without_latency_column_keeps_mode(monkeypatch):
    connection = FakeConnection(fail_latency_insert=True)
    monkeypatch.setattr("backend.history.get_connection", lambda: connection)
    sources = [{"id": "chunk-2", "score": 0.7, "path": "src/b.py"}]

    save_exchange("conversation", "question", "answer", [2], sources, 19, "hybrid", False)

    assert connection.rollbacks == 1
    assert assistant_payload(connection) == {
        "indices": [2], "sources": sources, "retrieval_mode": "hybrid", "latency_ms": 19,
        "insufficient_evidence": False,
    }
    assert connection.closed


def test_get_conversation_exposes_per_message_mode_and_legacy_metadata(monkeypatch):
    first = {"indices": [1], "sources": [{"id": "one"}], "retrieval_mode": "vector", "insufficient_evidence": True}
    second = {"indices": [1], "sources": [{"id": "two"}], "retrieval_mode": "keyword_identifier", "insufficient_evidence": False}
    legacy = {"indices": [], "sources": []}

    class HistoryCursor:
        description = [("id",), ("role",), ("content",), ("citations",), ("latency_ms",), ("created_at",)]

        def execute(self, *_args):
            pass

        def fetchall(self):
            return [
                (1, "assistant", "first", first, 1, None),
                (2, "assistant", "second", second, 2, None),
                (3, "assistant", "legacy", legacy, 3, None),
            ]

        def close(self):
            pass

    class HistoryConnection:
        def cursor(self):
            return HistoryCursor()

        def close(self):
            pass

    monkeypatch.setattr(db, "get_connection", lambda: HistoryConnection())
    result = main.conversation_messages("00000000-0000-0000-0000-000000000001")

    assert [message["citations"].get("retrieval_mode") for message in result["messages"]] == [
        "vector", "keyword_identifier", None,
    ]
    assert result["messages"][0]["citations"]["indices"] == [1]
    assert result["messages"][1]["citations"]["sources"] == [{"id": "two"}]
    assert [message["citations"].get("insufficient_evidence") for message in result["messages"]] == [
        True, False, None,
    ]
