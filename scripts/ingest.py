import json
import os
from pathlib import Path

import tiktoken
from dotenv import load_dotenv
from openai import OpenAI
from supabase import create_client


# --------------------------------------------------
# Configuration
# --------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "knowledge_base" / "manifest.json"

load_dotenv(ROOT / ".env")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

EMBEDDING_MODEL = os.getenv(
    "EMBEDDING_MODEL",
    "text-embedding-3-small"
)

CHUNK_SIZE = 500
CHUNK_OVERLAP = 50


# --------------------------------------------------
# Clients
# --------------------------------------------------

openai_client = OpenAI(api_key=OPENAI_API_KEY)
supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

encoder = tiktoken.get_encoding("cl100k_base")


# --------------------------------------------------
# Validation
# --------------------------------------------------

if not OPENAI_API_KEY:
    raise ValueError("OPENAI_API_KEY is missing")

if not SUPABASE_URL:
    raise ValueError("SUPABASE_URL is missing")

if not SUPABASE_KEY:
    raise ValueError("SUPABASE_KEY is missing")


# --------------------------------------------------
# Load manifest
# --------------------------------------------------

with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
    manifest = json.load(f)

documents = manifest["documents"]

print(f"Found {len(documents)} documents.")


# --------------------------------------------------
# Chunking
# --------------------------------------------------

def chunk_text(text):
    tokens = encoder.encode(text)

    chunks = []

    start = 0

    while start < len(tokens):
        end = start + CHUNK_SIZE

        chunk_tokens = tokens[start:end]
        chunk = encoder.decode(chunk_tokens)

        chunks.append(chunk)

        start += CHUNK_SIZE - CHUNK_OVERLAP

    return chunks


# --------------------------------------------------
# Process documents
# --------------------------------------------------

total_chunks = 0

for index, document in enumerate(documents, start=1):

    source_path = ROOT / document["path"]

    print(
        f"[{index}/{len(documents)}] "
        f"Processing {document['path']}"
    )

    if not source_path.exists():
        print("  WARNING: File not found. Skipping.")
        continue

    text = source_path.read_text(
        encoding="utf-8",
        errors="ignore"
    )

    chunks = chunk_text(text)

    print(f"  Created {len(chunks)} chunks.")

    # --------------------------------------------------
    # Generate embeddings
    # --------------------------------------------------

    response = openai_client.embeddings.create(
        model=EMBEDDING_MODEL,
        input=chunks
    )

    embeddings = [item.embedding for item in response.data]

    # --------------------------------------------------
    # Insert into Supabase
    # --------------------------------------------------

    rows = []

    for chunk_index, (chunk, embedding) in enumerate(
        zip(chunks, embeddings)
    ):

        rows.append({
            "content": chunk,
            "embedding": embedding,
            "source_path": document["path"],
            "repo": document["repo"],
            "doc_type": document["type"],
            "chunk_index": chunk_index,
            "metadata": {
                "filename": source_path.name
            }
        })

    if rows:
        supabase.table("documents").delete().eq(
            "source_path",
            document["path"]
    ).execute()

    supabase.table("documents").insert(rows).execute()

    total_chunks += len(rows)


print()
print("=" * 50)
print("INGESTION COMPLETE")
print("=" * 50)
print(f"Documents processed: {len(documents)}")
print(f"Total chunks inserted: {total_chunks}")