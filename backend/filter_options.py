"""Read-only discovery of repository and path metadata in the searchable corpus."""

from backend import db


def _literal_contains_pattern(value: str) -> str:
    """Escape LIKE metacharacters; SQL uses backslash as the explicit escape."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _page(cursor, limit: int):
    rows = cursor.fetchall()
    values = [row[0] for row in rows]
    has_more = len(values) > limit
    items = values[:limit]
    return {
        "items": items,
        "has_more": has_more,
        "next_cursor": items[-1] if has_more and items else None,
    }


def _run_query(sql: str, params: list, limit: int):
    connection = db.get_connection()
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute(sql, tuple(params))
        return _page(cursor, limit)
    finally:
        try:
            if cursor is not None:
                cursor.close()
        finally:
            connection.close()


def list_repositories(*, limit: int, cursor_value: str | None, search: str | None):
    predicates = [
        "c.repo IS NOT NULL",
        "btrim(c.repo, E' \\t\\n\\r') <> ''",
    ]
    params = []
    if cursor_value is not None:
        predicates.append("c.repo > %s")
        params.append(cursor_value)
    if search is not None:
        predicates.append("c.repo ILIKE %s ESCAPE E'\\\\'")
        params.append(_literal_contains_pattern(search))

    sql = f"""SELECT DISTINCT c.repo
              FROM public.chunks AS c
              WHERE {' AND '.join(predicates)}
              ORDER BY c.repo ASC
              LIMIT %s"""
    params.append(limit + 1)
    return _run_query(sql, params, limit)


def list_source_paths(
    *,
    limit: int,
    cursor_value: str | None,
    search: str | None,
    repo: str | None,
    doc_type: str | None,
):
    predicates = [
        "c.source_path IS NOT NULL",
        "btrim(c.source_path, E' \\t\\n\\r') <> ''",
    ]
    params = []
    if repo is not None:
        predicates.append("c.repo = %s")
        params.append(repo)
    if doc_type is not None:
        predicates.append("c.doc_type = %s")
        params.append(doc_type)
    if cursor_value is not None:
        predicates.append("c.source_path > %s")
        params.append(cursor_value)
    if search is not None:
        predicates.append("c.source_path ILIKE %s ESCAPE E'\\\\'")
        params.append(_literal_contains_pattern(search))

    sql = f"""SELECT DISTINCT c.source_path
              FROM public.chunks AS c
              WHERE {' AND '.join(predicates)}
              ORDER BY c.source_path ASC
              LIMIT %s"""
    params.append(limit + 1)
    return _run_query(sql, params, limit)
