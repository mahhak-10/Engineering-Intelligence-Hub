from backend import retrieval
import pytest


VECTOR_COLUMNS = [
    "chunk_id", "source_path", "doc_type", "repo", "heading_path", "symbol",
    "start_line", "end_line", "page_number", "text", "similarity",
]
HYBRID_COLUMNS = [*VECTOR_COLUMNS, "hybrid_score", "vector_rank", "text_rank"]


class FakeCursor:
    def __init__(self, columns, rows):
        self.description = [(column,) for column in columns]
        self.rows = rows
        self.sql = None
        self.params = None

    def execute(self, sql, params):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConnection:
    def __init__(self, columns, rows):
        self.fake_cursor = FakeCursor(columns, rows)

    def cursor(self):
        return self.fake_cursor

    def close(self):
        pass


class FakeEmbedding:
    def __init__(self):
        self.queries = []

    def embed(self, texts):
        self.queries.extend(texts)
        return [[0.1, 0.2] for _ in texts]


def vector_row(chunk_id, path, similarity):
    return (chunk_id, path, "code", "repo", None, None, 1, 2, None, "text", similarity)


def test_vector_retrieval_preserves_database_ranking_and_converts_similarity(monkeypatch):
    rows = [vector_row("best", "a.py", 0.93), vector_row("next", "b.py", 0.71)]
    connection = FakeConnection(VECTOR_COLUMNS, rows)
    embedder = FakeEmbedding()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)

    hits = retrieval.search_chunks("question", 2, embedder, mode="vector")

    assert embedder.queries == ["question"]
    assert "ORDER BY c.embedding <=> %s::vector" in connection.fake_cursor.sql
    assert [hit["chunk_id"] for hit in hits] == ["best", "next"]
    assert [hit["similarity"] for hit in hits] == [0.93, 0.71]
    assert [hit["rank"] for hit in hits] == [1, 2]


def test_hybrid_retrieval_preserves_fusion_order_and_converts_scores(monkeypatch):
    rows = [
        (*vector_row("fused-first", "a.py", 0.8), 0.04, 1, 3),
        (*vector_row("fused-second", "b.py", 0.9), 0.03, 2, 4),
    ]
    connection = FakeConnection(HYBRID_COLUMNS, rows)
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)

    hits = retrieval.search_chunks(
        "identifier", 2, FakeEmbedding(), mode="hybrid", hybrid_keyword_mode="or",
    )

    assert "ORDER BY fused.hybrid_score DESC" in connection.fake_cursor.sql
    assert "fts_simple @@ to_tsquery('simple', %s)" in connection.fake_cursor.sql
    assert [hit["chunk_id"] for hit in hits] == ["fused-first", "fused-second"]
    assert [hit["hybrid_score"] for hit in hits] == [0.04, 0.03]
    assert [hit["similarity"] for hit in hits] == [0.8, 0.9]
    assert [hit["vector_rank"] for hit in hits] == [1, 2]
    assert [hit["rank"] for hit in hits] == [1, 2]


def test_empty_vector_and_keyword_results_return_empty_lists(monkeypatch):
    vector_connection = FakeConnection(VECTOR_COLUMNS, [])
    monkeypatch.setattr(retrieval, "get_connection", lambda: vector_connection)
    assert retrieval.search_chunks("no match", 3, FakeEmbedding(), mode="vector") == []

    keyword_connection = FakeConnection(
        [*VECTOR_COLUMNS[:-1], "similarity", "keyword_score"], [],
    )
    monkeypatch.setattr(retrieval, "get_connection", lambda: keyword_connection)
    class MustNotEmbed:
        def embed(self, _texts):
            raise AssertionError("keyword mode must not embed")

    assert retrieval.search_chunks("no match", 3, MustNotEmbed(), mode="keyword_or") == []


def test_unknown_retrieval_mode_is_rejected_before_embedding_or_database(monkeypatch):
    class MustNotEmbed:
        def embed(self, _texts):
            raise AssertionError("invalid mode must fail before embedding")

    def no_database():
        raise AssertionError("invalid mode must fail before database access")

    monkeypatch.setattr(retrieval, "get_connection", no_database)
    try:
        retrieval.search_chunks("question", 3, MustNotEmbed(), mode="unrecognized")
    except ValueError as exc:
        assert "mode must be one of" in str(exc)
    else:
        raise AssertionError("unknown retrieval mode was accepted")


@pytest.mark.parametrize("invalid_score", [None, float("nan"), float("inf"), float("-inf"), "not-a-score", True])
def test_vector_retrieval_normalizes_missing_and_invalid_similarity(invalid_score, monkeypatch):
    connection = FakeConnection(VECTOR_COLUMNS, [vector_row("chunk", "a.py", invalid_score)])
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)

    hits = retrieval.search_chunks("question", 1, FakeEmbedding(), mode="vector")

    assert [hit["chunk_id"] for hit in hits] == ["chunk"]
    assert hits[0]["similarity"] is None


def test_vector_retrieval_preserves_finite_similarity():
    assert retrieval.finite_similarity(0.81) == 0.81
    assert retrieval.finite_similarity("0.81") == 0.81


@pytest.mark.parametrize("invalid_score", [None, float("nan"), float("inf"), float("-inf"), "not-a-score", True])
def test_keyword_retrieval_normalizes_missing_and_invalid_scores(invalid_score, monkeypatch):
    columns = [*VECTOR_COLUMNS[:-1], "similarity", "keyword_score"]
    row = (*vector_row("chunk", "a.py", invalid_score)[:-1], invalid_score, invalid_score)
    connection = FakeConnection(columns, [row])
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)

    hits = retrieval.search_chunks("question", 1, FakeEmbedding(), mode="keyword_or")

    assert hits[0]["similarity"] is None
    assert hits[0]["keyword_score"] is None
