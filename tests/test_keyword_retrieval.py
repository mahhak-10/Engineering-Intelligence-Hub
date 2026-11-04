from backend import retrieval


class FakeCursor:
    description = [
        (name,) for name in (
            "chunk_id", "source_path", "doc_type", "repo",
            "heading_path", "symbol", "start_line", "end_line",
            "text", "similarity", "keyword_score",
        )
    ]

    def __init__(self):
        self.sql = None
        self.params = None

    def execute(self, sql, params):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return [
            (f"id{i}", f"path{i // 2}.py", "code", "repo", None,
             None, 1, 2, "matched identifier", 0.5, 0.5)
            for i in range(5)
        ]

    def close(self):
        pass


class FakeConnection:
    def __init__(self):
        self.fake_cursor = FakeCursor()

    def cursor(self):
        return self.fake_cursor

    def close(self):
        pass


def test_keyword_uses_simple_websearch_and_source_cap(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)

    results = retrieval.search_chunks(
        "ECONNABORTED", 3, embedding_client=None, mode="keyword"
    )

    assert "websearch_to_tsquery('simple', %s)" in connection.fake_cursor.sql
    assert "c.fts_simple @@ query.tsq" in connection.fake_cursor.sql
    assert connection.fake_cursor.params == ("econnaborted", 30)
    assert len(results) == 3
    assert all(isinstance(result["similarity"], float) for result in results)
    assert [result["rank"] for result in results] == [1, 2, 3]


def test_keyword_mode_does_not_embed(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)

    class MustNotEmbed:
        def embed(self, _texts):
            raise AssertionError("keyword retrieval should not embed")

    assert retrieval.search_chunks(
        "raise_for_status", 2, MustNotEmbed(), mode="keyword"
    )


def test_zero_source_cap_means_no_cap(monkeypatch):
    monkeypatch.setattr(retrieval, "MAX_CHUNKS_PER_SOURCE", 0)
    rows = [
        {"chunk_id": str(index), "source_path": "same.py"}
        for index in range(4)
    ]

    results = retrieval.diversify_sources(rows, 4)

    assert [item["chunk_id"] for item in results] == ["0", "1", "2", "3"]


def test_keyword_filters_are_parameterized(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)

    retrieval.search_chunks(
        "ECONNABORTED", 2, None, mode="keyword",
        filters={"repo": "axios", "doc_type": "code"},
    )

    assert "c.repo = %s" in connection.fake_cursor.sql
    assert "c.doc_type = %s" in connection.fake_cursor.sql
    assert connection.fake_cursor.params == ("econnaborted", "axios", "code", 20)


def test_unknown_filter_is_rejected_before_database_call():
    try:
        retrieval.build_filter_sql({"embedding": "x"})
    except ValueError as exc:
        assert "Unsupported filters" in str(exc)
    else:
        raise AssertionError("Unknown filter was accepted")
