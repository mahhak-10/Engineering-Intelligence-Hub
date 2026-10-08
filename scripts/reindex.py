import json
import time
from pathlib import Path

from backend.db import supabase


CHUNKS_FILE = Path("data/chunks.jsonl")
BATCH_SIZE = 32


def load_chunks():
    with open(CHUNKS_FILE, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def get_existing_chunks():
    response = supabase.table("chunks").select(
        "chunk_id, content_hash"
    ).execute()

    return {
        row["chunk_id"]: row["content_hash"]
        for row in response.data
    }


def main():
    start = time.time()

    chunks = load_chunks()
    existing = get_existing_chunks()

    print(f"Chunks in file: {len(chunks)}")
    print(f"Chunks already in DB: {len(existing)}")

    to_index = [
        chunk
        for chunk in chunks
        if existing.get(chunk["chunk_id"]) != chunk["content_hash"]
    ]

    print(f"Chunks needing embeddings: {len(to_index)}")

    # Nothing changed, so don't load the embedding model.
    if not to_index:
        current_ids = {chunk["chunk_id"] for chunk in chunks}

        for chunk_id in existing:
            if chunk_id not in current_ids:
                supabase.table("chunks").delete().eq(
                    "chunk_id", chunk_id
                ).execute()

        elapsed = time.time() - start

        print()
        print("REINDEX COMPLETE")
        print("Chunks embedded: 0")
        print(f"Total chunks: {len(chunks)}")
        print(f"Time: {elapsed:.2f}s")
        return

    # Import only when embeddings are actually required.
    from backend.embedding_client import EmbeddingClient

    client = EmbeddingClient()

    embedded_count = 0

    for i in range(0, len(to_index), BATCH_SIZE):
        batch = to_index[i:i + BATCH_SIZE]

        texts = [chunk["text"] for chunk in batch]

        embeddings = client.embed(texts)

        rows = []

        for chunk, embedding in zip(batch, embeddings):
            rows.append({
                "chunk_id": chunk["chunk_id"],
                "content_hash": chunk["content_hash"],
                "source_path": chunk.get("source_path"),
                "doc_type": chunk.get("doc_type"),
                "repo": chunk.get("repo"),
                "heading_path": chunk.get("heading_path"),
                "symbol": chunk.get("symbol"),
                "start_line": chunk.get("start_line"),
                "end_line": chunk.get("end_line"),
                "text": chunk["text"],
                "embedding": embedding,
            })

        supabase.table("chunks").upsert(
            rows,
            on_conflict="chunk_id"
        ).execute()

        embedded_count += len(batch)

        print(
            f"Indexed {embedded_count}/{len(to_index)}"
        )

    # Delete chunks that no longer exist in chunks.jsonl.
    current_ids = {chunk["chunk_id"] for chunk in chunks}

    for chunk_id in existing:
        if chunk_id not in current_ids:
            supabase.table("chunks").delete().eq(
                "chunk_id", chunk_id
            ).execute()

    elapsed = time.time() - start

    print()
    print("REINDEX COMPLETE")
    print(f"Chunks embedded: {embedded_count}")
    print(f"Total chunks: {len(chunks)}")
    print(f"Time: {elapsed:.2f}s")


if __name__ == "__main__":
    main()