from backend import retrieval
import pytest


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


@pytest.mark.parametrize("mode", ["keyword_or", "keyword_identifier", "keyword_combined"])
def test_keyword_variants_do_not_embed(monkeypatch, mode):
    connection = FakeConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    class MustNotEmbed:
        def embed(self, _texts):
            raise AssertionError("keyword retrieval should not embed")
    assert retrieval.search_chunks("raise_for_status", 2, MustNotEmbed(), mode=mode)


def test_ablation_schema_name_is_restricted():
    assert retrieval.validate_schema_name("abl_0123abcd") == "abl_0123abcd"
    for name in ("public", "abl_bad", "abl_0123abcd;DROP SCHEMA public"):
        try:
            retrieval.validate_schema_name(name)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Unsafe schema name accepted: {name}")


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


def test_or_query_filters_stopwords_and_uses_or_tsquery():
    assert retrieval.build_or_tsquery("How does HTTPError raise_for_status work?") == (
        "httperror | raise_for_status | work"
    )


def test_identifier_query_finds_exact_and_dotted_tokens():
    found = retrieval.extract_identifier_terms(
        'Why does axios.defaults.timeout cause ECONNABORTED for "ERR_BAD_REQUEST"?'
    )
    assert "axios.defaults.timeout" in found
    assert "axios" in found
    assert "defaults" in found
    assert "timeout" in found
    assert "econnaborted" in found
    assert "err_bad_request" in found
    assert "401" in retrieval.extract_identifier_terms("HTTP 401 from endpoint")
    assert "foobar" in retrieval.extract_identifier_terms("fooBar is camelCase")
    assert "axios.defaults.timeout" in retrieval.extract_identifier_terms("axios.defaults.timeout")
    assert "axios.defaults.timeout" not in retrieval.build_identifier_tsquery("axios.defaults.timeout")
    assert "401" in retrieval.extract_identifier_terms("HTTP 401 from endpoint")
    assert "fooBar".lower() in retrieval.extract_identifier_terms("fooBar is camelCase")


def test_keyword_variants_use_simple_tsquery_and_source_cap(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    retrieval.search_chunks(
        "Why does raise_for_status throw HTTPError?", 2, None, mode="keyword_or"
    )
    assert "to_tsquery('simple', %s)" in connection.fake_cursor.sql
    assert "ts_rank_cd(c.fts_simple" in connection.fake_cursor.sql
    assert connection.fake_cursor.params == (
        "raise_for_status | throw | httperror", 20
    )


def test_combined_variant_parameters_include_broad_and_identifier_queries(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    retrieval.search_chunks("ECONNABORTED", 2, None, mode="keyword_combined")
    assert "query.broad_q || query.identifier_q" in connection.fake_cursor.sql
    broad, identifiers, limit = connection.fake_cursor.params
    assert "econnaborted" in broad
    assert "econnaborted" in identifiers
    assert limit == 20


def test_hybrid_accepts_weight_and_rrf_parameters(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)

    class Embed:
        def embed(self, _texts):
            return [[0.0, 0.1]]

    retrieval.search_chunks(
        "raise_for_status", 2, Embed(), mode="hybrid",
        hybrid_keyword_mode="or", vector_weight=1.0, keyword_weight=0.25, rrf_k=20,
    )
    assert "fts_simple @@ to_tsquery('simple', %s)" in connection.fake_cursor.sql
    assert connection.fake_cursor.params[-5:] == (1.0, 0.25, 20, "[0.0, 0.1]", 20)
