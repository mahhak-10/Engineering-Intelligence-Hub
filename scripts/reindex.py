
"""Validate and atomically reindex data/chunks.jsonl into public.chunks."""

import json
import math
import time
from pathlib import Path

from backend.db import get_connection

ROOT = Path(__file__).resolve().parents[1]
CHUNKS_FILE = ROOT / "data" / "chunks.jsonl"
BATCH_SIZE = 32
VECTOR_DIMENSIONS = 384

REQUIRED_FIELDS = (
    "chunk_id", "content_hash", "source_path", "doc_type", "repo", "text"
)

UPSERT_SQL = """
    INSERT INTO public.chunks (
        chunk_id, content_hash, source_path, doc_type, repo, heading_path,
        symbol, start_line, end_line, text, embedding
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
    ON CONFLICT (chunk_id) DO UPDATE SET
        content_hash = EXCLUDED.content_hash,
        source_path = EXCLUDED.source_path,
        doc_type = EXCLUDED.doc_type,
        repo = EXCLUDED.repo,
        heading_path = EXCLUDED.heading_path,
        symbol = EXCLUDED.symbol,
        start_line = EXCLUDED.start_line,
        end_line = EXCLUDED.end_line,
        text = EXCLUDED.text,
        embedding = EXCLUDED.embedding
"""


def load_chunks(chunks_file=CHUNKS_FILE):
    chunks = []

    with chunks_file.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue

            try:
                chunk = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid JSON on line {line_number}: {exc}"
                ) from exc

            if not isinstance(chunk, dict):
                raise ValueError(
                    f"Line {line_number} must contain a JSON object"
                )

            chunks.append(chunk)

    return chunks


def validate_chunks(chunks):
    if not chunks:
        raise ValueError("Chunk file is empty; refusing to reindex.")

    seen = set()

    for index, chunk in enumerate(chunks, start=1):
        missing = [
            field for field in REQUIRED_FIELDS if field not in chunk
        ]

        if missing:
            raise ValueError(
                f"Chunk {index} is missing fields: {missing}"
            )

        for field in REQUIRED_FIELDS:
            if (
                not isinstance(chunk[field], str)
                or not chunk[field].strip()
            ):
                raise ValueError(
                    f"Chunk {index}: invalid field '{field}'"
                )

        chunk_id = chunk["chunk_id"]

        if chunk_id in seen:
            raise ValueError(f"Duplicate chunk_id: {chunk_id}")

        seen.add(chunk_id)

        for field in ("start_line", "end_line", "token_count"):
            value = chunk.get(field)

            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool)
            ):
                raise ValueError(
                    f"Chunk {chunk_id}: {field} must be an integer or null"
                )

        for field in ("start_line", "end_line"):
            value = chunk.get(field)

            if value is not None and value < 1:
                raise ValueError(
                    f"Chunk {chunk_id}: {field} must be positive"
                )

    return seen


def validate_embedding(chunk_id, embedding):
    if (
        not isinstance(embedding, (list, tuple))
        or len(embedding) != VECTOR_DIMENSIONS
    ):
        raise ValueError(
            f"{chunk_id}: expected {VECTOR_DIMENSIONS}-dimension embedding"
        )

    for value in embedding:
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
        ):
            raise ValueError(
                f"{chunk_id}: embedding has an invalid numeric value"
            )


def prepare_embeddings(chunks, client):
    rows = []
    reused = 0
    generated = 0

    for offset in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[offset:offset + BATCH_SIZE]

        cached_flags = [
            client.cache.get(client.model_name, item["text"]) is not None
            for item in batch
        ]

        embeddings = client.embed([item["text"] for item in batch])

        if len(embeddings) != len(batch):
            raise ValueError(
                "Embedding count does not match input count"
            )

        for chunk, embedding, was_cached in zip(
            batch, embeddings, cached_flags
        ):
            validate_embedding(chunk["chunk_id"], embedding)

            reused += int(was_cached)
            generated += int(not was_cached)

            rows.append((
                chunk["chunk_id"],
                chunk["content_hash"],
                chunk["source_path"],
                chunk["doc_type"],
                chunk["repo"],
                chunk.get("heading_path"),
                chunk.get("symbol"),
                chunk.get("start_line"),
                chunk.get("end_line"),
                chunk["text"],
                json.dumps(embedding, allow_nan=False),
            ))

        print(
            f"Prepared embeddings: {min(offset + len(batch), len(chunks))}"
            f"/{len(chunks)}",
            flush=True,
        )

    return rows, reused, generated


def replace_database(conn, rows, current_ids):
    cur = conn.cursor()

    try:
        print("DEBUG 1: Reading existing chunk IDs...", flush=True)

        cur.execute("SELECT chunk_id, content_hash FROM public.chunks")
        existing_hashes = {row[0]: row[1] for row in cur.fetchall()}
        existing_ids = set(existing_hashes)
        stale_ids = existing_ids - current_ids
        rows_to_upsert = [
            row for row in rows if existing_hashes.get(row[0]) != row[1]
        ]

        print(
            f"DEBUG 2: Found {len(existing_ids)} existing IDs; "
            f"{len(stale_ids)} stale rows; "
            f"{len(rows_to_upsert)} rows need insert/update.",
            flush=True,
        )

        # Preserve unchanged indexed rows; only changed/new rows need database
        # writes. All writes and stale-row deletions remain one transaction.
        total_batches = (len(rows_to_upsert) + BATCH_SIZE - 1) // BATCH_SIZE

        for offset in range(0, len(rows_to_upsert), BATCH_SIZE):
            batch_number = offset // BATCH_SIZE + 1
            batch = rows_to_upsert[offset:offset + BATCH_SIZE]

            print(
                f"DEBUG 3: Upserting batch {batch_number}/{total_batches}...",
                flush=True,
            )

            cur.executemany(UPSERT_SQL, batch)

            print(
                f"DEBUG 4: Finished batch {batch_number}/{total_batches}.",
                flush=True,
            )

        print("DEBUG 5: Deleting stale rows...", flush=True)

        if stale_ids:
            cur.executemany(
                "DELETE FROM public.chunks WHERE chunk_id = %s",
                [(chunk_id,) for chunk_id in stale_ids],
            )

        print("DEBUG 6: Checking database integrity...", flush=True)

        cur.execute(
            "SELECT count(*), count(DISTINCT chunk_id) "
            "FROM public.chunks"
        )
        total, unique = cur.fetchone()

        cur.execute(
            "SELECT count(*) FROM public.chunks "
            "WHERE embedding IS NULL OR vector_dims(embedding) <> %s",
            (VECTOR_DIMENSIONS,),
        )
        bad_dimensions = cur.fetchone()[0]

        cur.execute(
            "SELECT count(*) FROM public.chunks WHERE fts IS NULL"
        )
        missing_fts = cur.fetchone()[0]

        if (
            total != len(rows)
            or unique != total
            or bad_dimensions != 0
            or missing_fts != 0
        ):
            raise RuntimeError(
                f"Validation failed: total={total}, expected={len(rows)}, "
                f"unique={unique}, invalid_embeddings={bad_dimensions}, "
                f"missing_fts={missing_fts}"
            )

        cur.execute(
            "SELECT indexname FROM pg_indexes "
            "WHERE schemaname = 'public' "
            "AND tablename = 'chunks' ORDER BY indexname"
        )
        indexes = [row[0] for row in cur.fetchall()]

        cur.execute(
            "SELECT count(*) FROM public.chunks "
            "WHERE fts @@ plainto_tsquery('english', 'timeout')"
        )
        timeout_matches = cur.fetchone()[0]

        print("DEBUG 7: Validation passed. Committing transaction...", flush=True)

        conn.commit()

        print("DEBUG 8: Commit successful.", flush=True)

        return total, stale_ids, indexes, timeout_matches

    except Exception:
        print("ERROR: Reindex failed; rolling back transaction.", flush=True)
        conn.rollback()
        raise

    finally:
        cur.close()


def main():
    started = time.time()

    chunks = load_chunks()
    current_ids = validate_chunks(chunks)

    print(
        f"Validated input chunks: {len(chunks)} (unique IDs)",
        flush=True,
    )

    from backend.embedding_client import EmbeddingClient

    client = EmbeddingClient()

    try:
        rows, reused, generated = prepare_embeddings(chunks, client)
    finally:
        client.cache.close()

    print("Connecting to Supabase...", flush=True)
    conn = get_connection()

    try:
        print("Connected. Starting database replacement...", flush=True)

        count, stale_ids, indexes, timeout_matches = replace_database(
            conn, rows, current_ids
        )

        print("Database replacement finished.", flush=True)

    finally:
        conn.close()
        print("Database connection closed.", flush=True)

    print("\nREINDEX COMPLETE")
    print(f"Input chunks: {len(chunks)}")
    print(f"Database rows: {count}")
    print(f"Cache reused: {reused}")
    print(f"New embeddings generated: {generated}")
    print(f"Stale rows removed: {len(stale_ids)}")
    print(f"Indexes: {', '.join(indexes) if indexes else '(none found)'}")
    print(f"FTS timeout matches: {timeout_matches}")
    print(f"Elapsed: {time.time() - started:.2f}s")


if __name__ == "__main__":
    main()
