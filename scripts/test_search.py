
import json

from backend.db import get_connection
from backend.embedding_client import EmbeddingClient


QUERY = "How do I set a timeout in requests?"
MATCH_COUNT = 5


def main():
    client = EmbeddingClient()
    conn = get_connection()

    try:
        query_embedding = client.embed([QUERY])[0]

        sql = """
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

        embedding_param = json.dumps(query_embedding)

        cur = conn.cursor()

        try:
            cur.execute(
                sql,
                (embedding_param, embedding_param, MATCH_COUNT),
            )
            results = cur.fetchall()
            columns = [desc[0] for desc in cur.description]
        finally:
            cur.close()

        print(f"\nQuery: {QUERY}\n")

        for i, values in enumerate(results, 1):
            row = dict(zip(columns, values))

            print(f"--- Result {i} ---")
            print(f"Similarity: {row['similarity']:.4f}")
            print(f"Repo: {row['repo']}")
            print(f"Source: {row['source_path']}")
            print(f"Heading: {row['heading_path']}")
            print(f"Text:\n{row['text'][:500]}")
            print()

        print(f"Results returned: {len(results)}")

    finally:
        conn.close()
        client.cache.close()


if __name__ == "__main__":
    main()
