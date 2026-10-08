from backend.db import supabase
from backend.embedding_client import EmbeddingClient


query = "How do I set a timeout in requests?"

client = EmbeddingClient()
query_embedding = client.embed([query])[0]

result = supabase.rpc(
    "match_chunks",
    {
        "query_embedding": query_embedding,
        "match_count": 5
    }
).execute()

print(f"\nQuery: {query}\n")

for i, row in enumerate(result.data, 1):
    print(f"--- Result {i} ---")
    print(f"Similarity: {row.get('similarity')}")
    print(f"Repo: {row.get('repo')}")
    print(f"Source: {row.get('source_path')}")
    print(row.get("text", "")[:500])
    print()