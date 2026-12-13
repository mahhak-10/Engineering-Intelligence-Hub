import math
import re
import json
import time
from functools import wraps

from backend.db import get_connection
from evaluation.benchmark_routing import BenchmarkRoute, BenchmarkRoutingError, VerifiedBenchmarkExecution

RRF_K = 60
CANDIDATE_MULTIPLIER = 10
MAX_CHUNKS_PER_SOURCE = 2
KEYWORD_TEXT_SEARCH_CONFIG = "simple"
KEYWORD_MODES = {"keyword", "keyword_or", "keyword_identifier", "keyword_combined"}
HYBRID_KEYWORD_MODES = {"legacy", "or", "identifier", "combined"}

CHUNK_ID_PATTERN = re.compile(r"^[a-f0-9]{64}$")


def finite_similarity(value):
    """Return a usable finite score, or None when retrieval supplied no valid score."""
    if value is None or isinstance(value, bool):
        return None
    try:
        score = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return score if math.isfinite(score) else None


def _sanitize_benchmark_errors(retrieve):
    @wraps(retrieve)
    def wrapped(*args, **kwargs):
        try:
            return retrieve(*args, **kwargs)
        except BenchmarkRoutingError:
            raise
        except Exception as exc:
            if kwargs.get("benchmark") is None:
                raise
            raise BenchmarkRoutingError(
                f"Frozen benchmark retrieval failed: {type(exc).__name__}"
            ) from None
    return wrapped


@_sanitize_benchmark_errors
def get_source_chunk(chunk_id, *, benchmark=None, benchmark_connection_factory=None):
    """Fetch one corpus chunk by its stable SHA-256 identifier."""
    adapter = _benchmark_adapter(None, benchmark, benchmark_connection_factory)
    if adapter is not None:
        return adapter.source_chunk(chunk_id)
    if not isinstance(chunk_id, str) or not CHUNK_ID_PATTERN.fullmatch(chunk_id):
        raise ValueError("chunk_id must be a 64-character lowercase hexadecimal id")
    return _lookup_in_relation(chunk_id, "public.chunks", _run_legacy_query)


def _lookup_in_relation(chunk_id, table, run_query):
    def lookup(cur, _vector_schema):
        cur.execute(
            f"""SELECT c.chunk_id, c.source_path, c.doc_type, c.repo, c.heading_path, c.symbol,
                       c.start_line, c.end_line, (to_jsonb(c)->>'page_number')::integer AS page_number, c.text
                FROM {table} c WHERE c.chunk_id = %s""",
            (chunk_id,),
        )
        row = cur.fetchone()
        return None if row is None else dict(zip((d[0] for d in cur.description), row))

    return run_query(lookup)


VECTOR_SEARCH_SQL = """
    SELECT
        chunk_id,
        source_path,
        doc_type,
        repo,
        heading_path,
        symbol,
        start_line,
        end_line,
        (to_jsonb(c)->>'page_number')::integer AS page_number,
        text,
        1 - (embedding <=> %s::vector) AS similarity
    FROM public.chunks AS c
    WHERE TRUE{filters}
    ORDER BY c.embedding <=> %s::vector
    LIMIT %s
"""

HYBRID_SEARCH_SQL = """
    WITH vector_ranked AS (
        SELECT
            chunk_id,
            ROW_NUMBER() OVER (
                ORDER BY embedding <=> %s::vector
            ) AS vector_rank
        FROM public.chunks AS c
        WHERE TRUE{vector_filters}
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s
    ),
    text_ranked AS (
        SELECT
            chunk_id,
            ROW_NUMBER() OVER (
                ORDER BY ts_rank_cd(
                    fts, to_tsquery('english', %s)
                ) DESC
            ) AS text_rank
        FROM public.chunks AS c
        WHERE fts @@ to_tsquery('english', %s){text_filters}
        ORDER BY ts_rank_cd(
            fts, to_tsquery('english', %s)
        ) DESC
        LIMIT %s
    ),
    ranked_chunks AS (
        SELECT chunk_id, vector_rank AS rank_position, 1.0 AS weight
        FROM vector_ranked
        UNION ALL
        SELECT chunk_id, text_rank AS rank_position, 1.0 AS weight
        FROM text_ranked
    ),
    fused AS (
        SELECT
            chunk_id,
            SUM(weight / (%s + rank_position)) AS hybrid_score
        FROM ranked_chunks
        GROUP BY chunk_id
    )
    SELECT
        c.chunk_id,
        c.source_path,
        c.doc_type,
        c.repo,
        c.heading_path,
        c.symbol,
        c.start_line,
        c.end_line,
        (to_jsonb(c)->>'page_number')::integer AS page_number,
        c.text,
        1 - (c.embedding <=> %s::vector) AS similarity,
        fused.hybrid_score,
        vr.vector_rank,
        tr.text_rank
    FROM fused
    JOIN public.chunks AS c ON c.chunk_id = fused.chunk_id
    LEFT JOIN vector_ranked AS vr ON vr.chunk_id = c.chunk_id
    LEFT JOIN text_ranked AS tr ON tr.chunk_id = c.chunk_id
    ORDER BY fused.hybrid_score DESC
    LIMIT %s
"""

KEYWORD_SEARCH_SQL = """
    WITH query AS (
        SELECT websearch_to_tsquery('simple', %s) AS tsq
    )
    SELECT
        c.chunk_id,
        c.source_path,
        c.doc_type,
        c.repo,
        c.heading_path,
        c.symbol,
        c.start_line,
        c.end_line,
        (to_jsonb(c)->>'page_number')::integer AS page_number,
        c.text,
        ts_rank(c.fts_simple, query.tsq) AS similarity,
        ts_rank(c.fts_simple, query.tsq) AS keyword_score
    FROM public.chunks AS c
    CROSS JOIN query
    WHERE c.fts_simple @@ query.tsq{filters}
    ORDER BY keyword_score DESC, c.chunk_id
    LIMIT %s
"""

KEYWORD_TSQUERY_SQL = """
    WITH query AS (SELECT to_tsquery('simple', %s) AS tsq)
    SELECT c.chunk_id, c.source_path, c.doc_type, c.repo, c.heading_path,
           c.symbol, c.start_line, c.end_line, (to_jsonb(c)->>'page_number')::integer AS page_number, c.text,
           ts_rank_cd(c.fts_simple, query.tsq) AS similarity,
           ts_rank_cd(c.fts_simple, query.tsq) AS keyword_score
    FROM public.chunks AS c CROSS JOIN query
    WHERE c.fts_simple @@ query.tsq{filters}
    ORDER BY keyword_score DESC, c.chunk_id
    LIMIT %s
"""

KEYWORD_COMBINED_SQL = """
    WITH query AS (
        SELECT to_tsquery('simple', %s) AS broad_q,
               to_tsquery('simple', %s) AS identifier_q
    )
    SELECT c.chunk_id, c.source_path, c.doc_type, c.repo, c.heading_path,
           c.symbol, c.start_line, c.end_line, (to_jsonb(c)->>'page_number')::integer AS page_number, c.text,
           (ts_rank_cd(c.fts_simple, query.broad_q) +
            2.0 * ts_rank_cd(c.fts_simple, query.identifier_q)) AS similarity,
           (ts_rank_cd(c.fts_simple, query.broad_q) +
            2.0 * ts_rank_cd(c.fts_simple, query.identifier_q)) AS keyword_score
    FROM public.chunks AS c CROSS JOIN query
    WHERE c.fts_simple @@ (query.broad_q || query.identifier_q){filters}
    ORDER BY keyword_score DESC, c.chunk_id
    LIMIT %s
"""


FILTER_COLUMNS = {
    "repo": "repo",
    "doc_type": "doc_type",
    "source_path": "source_path",
}


def build_filter_sql(filters, alias="c"):
    if filters is None:
        filters = {}
    if not isinstance(filters, dict):
        raise ValueError("filters must be a mapping")
    unknown = set(filters) - set(FILTER_COLUMNS)
    if unknown:
        raise ValueError(f"Unsupported filters: {sorted(unknown)}")
    clauses = []
    values = []
    for name in ("repo", "doc_type", "source_path"):
        value = filters.get(name)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Filter {name} must be a non-empty string")
        clauses.append(f" AND {alias}.{FILTER_COLUMNS[name]} = %s")
        values.append(value)
    return "".join(clauses), values



def build_keyword_query(query):
    words = re.findall(r"[a-zA-Z0-9_]+", query.lower())

    synonyms = {
        "credentials": ["auth", "authentication"],
        "credential": ["auth", "authentication"],
        "transport": ["adapter", "connection"],
        "failures": ["error", "exception"],
        "failure": ["error", "exception"],
        "defaults": ["default", "merge", "config"],
        "default": ["merge", "config"],
        "timeouts": ["timeout", "abort"],
        "limits": ["timeout"],
        "interceptors": ["interceptor"],
    }

    stop_words = {
        "how", "does", "do", "the", "a", "an", "is", "are",
        "what", "which", "and", "or", "to", "for", "in",
        "of", "with", "from", "may", "can", "that", "by",
        "caller", "developer", "team", "outgoing",
    }

    keywords = []
    for word in words:
        if len(word) > 2 and word not in stop_words:
            candidates = [word, *synonyms.get(word, [])]
            for candidate in candidates:
                if candidate not in keywords:
                    keywords.append(candidate)

    return " | ".join(keywords)


IDENTIFIER_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does",
    "for", "from", "how", "in", "is", "it", "of", "on", "or", "the",
    "to", "was", "what", "when", "where", "which", "why", "with",
}
OR_STOP_WORDS = IDENTIFIER_STOP_WORDS | {
    "about", "after", "again", "all", "also", "any", "because", "before",
    "between", "could", "did", "each", "get", "has", "have", "here", "into",
    "just", "more", "most", "not", "only", "other", "out", "over", "same",
    "should", "some", "such", "than", "then", "there", "these", "they",
    "this", "those", "through", "under", "up", "very", "will", "would",
}
IDENTIFIER_PATTERN = re.compile(
    r"(?:[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+)"
    r"|(?:[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+)"
    r"|(?:[a-z0-9]+(?:_[a-z0-9]+)+)"
    r"|(?:[A-Za-z]+[0-9]+[A-Za-z0-9_-]*)"
    r"|(?:[1-5][0-9]{2}|[1-5]xx)"
    r"|(?:[A-Z]{2,}[a-z][A-Za-z0-9]*)"
    r"|(?:[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)"
    r"|(?:[a-z]+[A-Z][A-Za-z0-9]*)"
    r"|(?:[A-Z][a-z][a-z0-9]*)"
    r"|(?:[A-Z]{3,}[A-Z0-9]*)"
)


def build_or_tsquery(query):
    """Build a safe, stopword-filtered OR tsquery from natural language."""
    base = build_keyword_query(query).split(" | ")
    terms = []
    for term in base:
        normalized = term.lower()
        if normalized and normalized not in OR_STOP_WORDS and normalized not in terms:
            terms.append(normalized)
    return " | ".join(terms)


def extract_identifier_terms(query):
    """Extract source-code identifiers, dotted names, quoted text and codes."""
    found = []
    quoted = re.findall(r"(?:\"([^\"]+)\"|'([^']+)'|`([^`]+)`)", query)
    candidates = [next(value for value in groups if value) for groups in quoted]
    candidates.extend(IDENTIFIER_PATTERN.findall(query))
    for candidate in candidates:
        parts = re.findall(r"[A-Za-z0-9_$]+", candidate)
        exact_candidate = [candidate] if candidate else []
        for term in [*exact_candidate, *parts]:
            normalized = term.lower().strip("_$.")
            if (len(normalized) > 1 and normalized not in IDENTIFIER_STOP_WORDS
                    and normalized not in found):
                found.append(normalized)
    return found


def terms_to_tsquery(terms):
    # All terms come from a restricted alphanumeric/underscore token grammar.
    return " | ".join(re.sub(r"[^a-zA-Z0-9_$]", "", term) for term in terms if term)


def build_identifier_tsquery(query):
    expanded = []
    for term in extract_identifier_terms(query):
        expanded.extend(term.split(".") if "." in term else [term])
    return terms_to_tsquery(expanded)


def keyword_query_for_mode(query, mode):
    if mode in {"keyword_or", "or"}:
        return build_or_tsquery(query)
    if mode in {"keyword_identifier", "identifier"}:
        return build_identifier_tsquery(query)
    if mode in {"keyword_combined", "combined"}:
        return build_or_tsquery(query), build_identifier_tsquery(query)
    if mode in {"keyword", "legacy"}:
        return build_keyword_query(query).replace(" | ", " OR ")
    raise ValueError(f"Unknown keyword mode: {mode}")


def _benchmark_adapter(schema_name, benchmark, benchmark_connection_factory):
    if benchmark is None:
        if benchmark_connection_factory is not None:
            raise BenchmarkRoutingError("Benchmark connection requires an explicit benchmark route")
        return None
    if type(benchmark) is not BenchmarkRoute or schema_name is not None:
        raise BenchmarkRoutingError("Invalid or conflicting frozen benchmark route")
    if (type(benchmark_connection_factory) is not VerifiedBenchmarkExecution
            or benchmark_connection_factory.route != benchmark):
        raise BenchmarkRoutingError("Frozen benchmark retrieval requires an explicit connection adapter bound to this publication")
    return benchmark_connection_factory


def _run_legacy_query(action):
    conn = get_connection()
    try:
        cur = conn.cursor()
        try:
            return action(cur, None)
        finally:
            cur.close()
    finally:
        conn.close()


@_sanitize_benchmark_errors
def count_keyword_matches(query, mode="keyword", schema_name=None, *,
                          benchmark=None, benchmark_connection_factory=None):
    """Count rows matching a keyword query for benchmark diagnostics."""
    adapter = _benchmark_adapter(schema_name, benchmark, benchmark_connection_factory)
    if adapter is not None:
        return adapter.keyword_count(query, mode)
    schema = validate_schema_name(schema_name)
    return _count_in_relation(query, mode, f"{schema or 'public'}.chunks", _run_legacy_query)


def _count_in_relation(query, mode, table, run_query):
    def query_count(cur, _vector_schema):
        if mode == "keyword":
            sql = f"SELECT count(*) FROM {table} c WHERE c.fts_simple @@ websearch_to_tsquery('simple', %s)"
            params = (keyword_query_for_mode(query, mode),)
        elif mode == "keyword_combined":
            broad, identifiers = keyword_query_for_mode(query, mode)
            sql = f"""SELECT count(*) FROM {table} c
                     WHERE c.fts_simple @@ (to_tsquery('simple', %s) || to_tsquery('simple', %s))"""
            params = (broad, identifiers)
        else:
            tsquery = keyword_query_for_mode(query, mode)
            sql = f"SELECT count(*) FROM {table} c WHERE c.fts_simple @@ to_tsquery('simple', %s)"
            params = (tsquery,)
        cur.execute(sql, params)
        return int(cur.fetchone()[0])

    return run_query(query_count)


def diversify_sources(results, match_count):
    selected = []
    source_counts = {}

    for item in results:
        source = item.get("source_path") or ""

        if (
            not MAX_CHUNKS_PER_SOURCE
            or source_counts.get(source, 0) < MAX_CHUNKS_PER_SOURCE
        ):
            selected.append(item)
            source_counts[source] = source_counts.get(source, 0) + 1

        if len(selected) == match_count:
            break

    if len(selected) < match_count:
        selected_ids = {item["chunk_id"] for item in selected}

        for item in results:
            if item["chunk_id"] not in selected_ids:
                selected.append(item)
                selected_ids.add(item["chunk_id"])

            if len(selected) == match_count:
                break

    for rank, item in enumerate(selected, start=1):
        item["rank"] = rank

    return selected


def validate_schema_name(schema_name):
    if schema_name is None:
        return None
    if not isinstance(schema_name, str) or not re.fullmatch(r"abl_[a-f0-9]{8}", schema_name):
        raise ValueError("schema_name must be a generated abl_<8 hex> name")
    return schema_name


@_sanitize_benchmark_errors
def search_chunks(query, match_count, embedding_client, mode="vector", filters=None,
                  hybrid_keyword_mode="legacy", vector_weight=1.0,
                  keyword_weight=1.0, rrf_k=None, schema_name=None, *,
                  benchmark=None, benchmark_connection_factory=None):
    adapter = _benchmark_adapter(schema_name, benchmark, benchmark_connection_factory)
    if adapter is not None:
        if embedding_client is not None:
            raise BenchmarkRoutingError("Frozen retrieval owns its query embedding client")
        return adapter.search(
            query, match_count, mode=mode, filters=filters, hybrid_keyword_mode=hybrid_keyword_mode,
            vector_weight=vector_weight, keyword_weight=keyword_weight, rrf_k=rrf_k,
        )
    _validate_search(match_count, mode, hybrid_keyword_mode, vector_weight, keyword_weight)
    schema = validate_schema_name(schema_name)
    return _search_in_relation(
        query, match_count, mode, filters, hybrid_keyword_mode, vector_weight, keyword_weight,
        rrf_k, f"{schema or 'public'}.chunks", _run_legacy_query,
        lambda: embedding_client.embed([query])[0],
    )


def _validate_search(match_count, mode, hybrid_keyword_mode, vector_weight, keyword_weight):
    if (
        not isinstance(match_count, int)
        or isinstance(match_count, bool)
        or match_count < 1
    ):
        raise ValueError("match_count must be a positive integer")

    valid_modes = {"vector", "hybrid", *KEYWORD_MODES}
    if mode not in valid_modes:
        raise ValueError(f"mode must be one of {sorted(valid_modes)}")
    if hybrid_keyword_mode not in HYBRID_KEYWORD_MODES:
        raise ValueError(f"hybrid_keyword_mode must be one of {sorted(HYBRID_KEYWORD_MODES)}")
    if vector_weight <= 0 or keyword_weight <= 0:
        raise ValueError("RRF weights must be positive")


def _search_in_relation(query, match_count, mode, filters, hybrid_keyword_mode, vector_weight,
                        keyword_weight, rrf_k, chunks_table, run_query, embed_query):
    candidate_count = match_count * CANDIDATE_MULTIPLIER
    filter_sql, filter_params = build_filter_sql(filters)

    # Keyword-only retrieval does not load or invoke the embedding model.
    if mode in KEYWORD_MODES:
        def search_keyword(cur, _vector_schema):
            keyword_query = keyword_query_for_mode(query, mode)
            keyword_filter_sql = filter_sql
            if mode == "keyword":
                sql = KEYWORD_SEARCH_SQL
                params = (keyword_query, *filter_params, candidate_count)
            elif mode == "keyword_combined":
                sql = KEYWORD_COMBINED_SQL
                params = (*keyword_query, *filter_params, candidate_count)
            else:
                sql = KEYWORD_TSQUERY_SQL
                params = (keyword_query, *filter_params, candidate_count)
            sql = sql.replace("public.chunks", chunks_table)
            cur.execute(sql.replace("{filters}", keyword_filter_sql), params)
            columns = [description[0] for description in cur.description]
            results = [dict(zip(columns, row)) for row in cur.fetchall()]
            for item in results:
                item["similarity"] = finite_similarity(item.get("similarity"))
                item["keyword_score"] = finite_similarity(item.get("keyword_score"))
            return diversify_sources(results, match_count)

        return run_query(search_keyword)

    embedding_start = time.perf_counter()
    query_embedding = embed_query()
    embedding_ms = (time.perf_counter() - embedding_start) * 1000

    embedding_param = json.dumps(query_embedding)

    connect_start = time.perf_counter()

    def search_vector(cur, vector_schema):
        connect_ms = (time.perf_counter() - connect_start) * 1000
        execute_start = time.perf_counter()

        if mode == "vector":
            cur.execute(
                _route_vector_sql(VECTOR_SEARCH_SQL, chunks_table, vector_schema).replace("{filters}", filter_sql),
                (embedding_param, *filter_params, embedding_param, candidate_count),
            )
        else:
            if hybrid_keyword_mode == "legacy":
                keyword_query = build_keyword_query(query)
                text_sql = HYBRID_SEARCH_SQL
            else:
                keyword_query = keyword_query_for_mode(query, hybrid_keyword_mode)
                if hybrid_keyword_mode == "combined":
                    broad, identifiers = keyword_query
                    keyword_query = " | ".join(
                        part for part in (f"({broad})" if broad else "",
                                          f"({identifiers})" if identifiers else "")
                        if part
                    )
                text_sql = (HYBRID_SEARCH_SQL
                            .replace("to_tsquery('english', %s)", "to_tsquery('simple', %s)")
                            .replace("fts @@", "fts_simple @@"))

            sql = _route_vector_sql(text_sql, chunks_table, vector_schema)
            sql = sql.replace("1.0 AS weight", "%s::double precision AS weight", 1)
            sql = sql.replace("1.0 AS weight", "%s::double precision AS weight", 1)

            cur.execute(
                sql.replace("{vector_filters}", filter_sql)
                .replace("{text_filters}", filter_sql),
                (
                    embedding_param,
                    *filter_params,
                    embedding_param,
                    candidate_count,
                    keyword_query,
                    keyword_query,
                    *filter_params,
                    keyword_query,
                    candidate_count,
                    vector_weight,
                    keyword_weight,
                    RRF_K if rrf_k is None else rrf_k,
                    embedding_param,
                    candidate_count,
                ),
            )

        execute_ms = (time.perf_counter() - execute_start) * 1000

        fetch_start = time.perf_counter()
        columns = [description[0] for description in cur.description]
        rows = cur.fetchall()
        fetch_ms = (time.perf_counter() - fetch_start) * 1000

        convert_start = time.perf_counter()
        results = [dict(zip(columns, row)) for row in rows]

        for item in results:
            item["similarity"] = finite_similarity(item.get("similarity"))

            if "hybrid_score" in item:
                item["hybrid_score"] = finite_similarity(item.get("hybrid_score"))

            for rank_key in ("vector_rank", "text_rank"):
                if item.get(rank_key) is not None:
                    item[rank_key] = int(item[rank_key])

        final_results = diversify_sources(results, match_count)
        convert_ms = (time.perf_counter() - convert_start) * 1000

        print(
            f"[retrieval] connect={connect_ms:.0f} ms | "
            f"embedding={embedding_ms:.0f} ms | "
            f"execute={execute_ms:.0f} ms | "
            f"fetch={fetch_ms:.0f} ms | "
            f"convert+rerank={convert_ms:.0f} ms",
            flush=True,
        )

        return final_results

    return run_query(search_vector)


def _route_vector_sql(sql, table, vector_schema):
    sql = sql.replace("public.chunks", table)
    if vector_schema is not None:
        # Publication may install pgvector outside the retrieval user's search path.
        sql = sql.replace("::vector", f'::"{vector_schema}".vector')
        sql = sql.replace("<=>", f'OPERATOR("{vector_schema}".<=>)')
    return sql
