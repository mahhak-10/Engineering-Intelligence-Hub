import re
import json
import time

from backend.db import get_connection

RRF_K = 60
CANDIDATE_MULTIPLIER = 10
MAX_CHUNKS_PER_SOURCE = 2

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
    FROM public.chunks
    ORDER BY embedding <=> %s::vector
    LIMIT %s
"""

HYBRID_SEARCH_SQL = """
    WITH vector_ranked AS (
        SELECT
            chunk_id,
            ROW_NUMBER() OVER (
                ORDER BY embedding <=> %s::vector
            ) AS vector_rank
        FROM public.chunks
        ORDER BY embedding <=> %s::vector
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
        FROM public.chunks
        WHERE fts @@ to_tsquery('english', %s)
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

        if source_counts.get(source, 0) < MAX_CHUNKS_PER_SOURCE:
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


def search_chunks(query, match_count, embedding_client, mode="vector"):
    if (
        not isinstance(match_count, int)
        or isinstance(match_count, bool)
        or match_count < 1
    ):
        raise ValueError("match_count must be a positive integer")

    if mode not in {"vector", "hybrid"}:
        raise ValueError("mode must be 'vector' or 'hybrid'")

    embedding_start = time.perf_counter()
    query_embedding = embedding_client.embed([query])[0]
    embedding_ms = (time.perf_counter() - embedding_start) * 1000

    embedding_param = json.dumps(query_embedding)
    candidate_count = match_count * CANDIDATE_MULTIPLIER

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
                VECTOR_SEARCH_SQL,
                (embedding_param, embedding_param, candidate_count),
            )
        else:
            keyword_query = build_keyword_query(query)

            cur.execute(
                HYBRID_SEARCH_SQL,
                (
                    embedding_param,
                    embedding_param,
                    candidate_count,
                    keyword_query,
                    keyword_query,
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
