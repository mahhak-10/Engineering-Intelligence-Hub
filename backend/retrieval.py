import re
import json
import time
import re

from backend.db import get_connection

RRF_K = 60
CANDIDATE_MULTIPLIER = 10
MAX_CHUNKS_PER_SOURCE = 2
KEYWORD_TEXT_SEARCH_CONFIG = "simple"

CHUNK_ID_PATTERN = re.compile(r"^[a-f0-9]{64}$")


def get_source_chunk(chunk_id):
    """Fetch one corpus chunk by its stable SHA-256 identifier."""
    if not isinstance(chunk_id, str) or not CHUNK_ID_PATTERN.fullmatch(chunk_id):
        raise ValueError("chunk_id must be a 64-character lowercase hexadecimal id")
    conn = get_connection()
    cur = None
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT chunk_id, source_path, doc_type, repo, heading_path, symbol,
                      start_line, end_line, text
               FROM public.chunks WHERE chunk_id = %s""",
            (chunk_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return dict(zip((d[0] for d in cur.description), row))
    finally:
        if cur is not None:
            cur.close()
        conn.close()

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
        c.text,
        ts_rank(c.fts_simple, query.tsq) AS similarity,
        ts_rank(c.fts_simple, query.tsq) AS keyword_score
    FROM public.chunks AS c
    CROSS JOIN query
    WHERE c.fts_simple @@ query.tsq{filters}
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
    import re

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


def search_chunks(query, match_count, embedding_client, mode="vector", filters=None):
    if (
        not isinstance(match_count, int)
        or isinstance(match_count, bool)
        or match_count < 1
    ):
        raise ValueError("match_count must be a positive integer")

    if mode not in {"vector", "hybrid", "keyword"}:
        raise ValueError("mode must be 'vector', 'hybrid', or 'keyword'")

    candidate_count = match_count * CANDIDATE_MULTIPLIER
    filter_sql, filter_params = build_filter_sql(filters)

    # Keyword-only retrieval does not load or invoke the embedding model.
    if mode == "keyword":
        conn = None
        cur = None
        try:
            conn = get_connection()
            cur = conn.cursor()
            keyword_query = build_keyword_query(query).replace(" | ", " OR ")
            cur.execute(
                KEYWORD_SEARCH_SQL.replace("{filters}", filter_sql),
                (keyword_query, *filter_params, candidate_count),
            )
            columns = [description[0] for description in cur.description]
            results = [dict(zip(columns, row)) for row in cur.fetchall()]
            for item in results:
                item["similarity"] = float(item["similarity"])
                item["keyword_score"] = float(item["keyword_score"])
            return diversify_sources(results, match_count)
        finally:
            if cur is not None:
                cur.close()
            if conn is not None:
                conn.close()

    embedding_start = time.perf_counter()
    query_embedding = embedding_client.embed([query])[0]
    embedding_ms = (time.perf_counter() - embedding_start) * 1000

    embedding_param = json.dumps(query_embedding)

    conn = None
    cur = None

    try:
        connect_start = time.perf_counter()
        conn = get_connection()
        connect_ms = (time.perf_counter() - connect_start) * 1000
        cur = conn.cursor()

        execute_start = time.perf_counter()

        if mode == "vector":
            cur.execute(
                VECTOR_SEARCH_SQL.replace("{filters}", filter_sql),
                (embedding_param, *filter_params, embedding_param, candidate_count),
            )
        else:
            keyword_query = build_keyword_query(query)

            cur.execute(
                HYBRID_SEARCH_SQL.replace("{vector_filters}", filter_sql)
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
                    RRF_K,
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
            if item.get("similarity") is not None:
                item["similarity"] = float(item["similarity"])

            if item.get("hybrid_score") is not None:
                item["hybrid_score"] = float(item["hybrid_score"])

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

    finally:
        if cur is not None:
            cur.close()

        if conn is not None:
            conn.close()
