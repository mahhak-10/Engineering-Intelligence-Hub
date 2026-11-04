import hashlib
import json
import statistics
import argparse
from pathlib import Path

from backend.ingest.docs import chunk_document
from backend.ingest.python_code import chunk_python
from backend.ingest.javascript import chunk_javascript
from backend.ingest.issues import chunk_issue
from backend.ingest.token_utils import count_tokens, truncate_tokens, window_text_with_lines


ROOT = Path(__file__).resolve().parent.parent

MANIFEST_PATH = ROOT / "knowledge_base" / "manifest.json"
OUTPUT_PATH = ROOT / "data" / "chunks.jsonl"


def read_text(path):
    return path.read_text(encoding="utf-8", errors="ignore")


def route_chunker(source_path, doc_type, text):
    suffix = Path(source_path).suffix.lower()

    if doc_type == "doc":
        return chunk_document(text, Path(source_path).suffix.lower())

    if doc_type == "code":
        if suffix == ".py":
            return chunk_python(text)

        if suffix in {".js", ".jsx", ".ts", ".tsx"}:
            return chunk_javascript(text, source_path)

        return [{
            "text": text.strip(),
            "start_line": 1,
            "end_line": len(text.splitlines()),
            "symbol": None,
        }]

    if doc_type in {"issue", "incident"}:
        return chunk_issue(text, source_path)

    return [{
        "text": text.strip(),
        "start_line": 1,
        "end_line": len(text.splitlines()),
        "symbol": None,
    }]


def make_hash(source_path, offset, content):
    value = f"{source_path}|{offset}|{content}"

    return hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()


def make_header(repo, source_path, heading_path=None, symbol=None, enabled=True):
    if not enabled:
        return ""
    parts = [
        repo,
        source_path,
    ]

    if heading_path:
        parts.append(heading_path)
    elif symbol:
        parts.append(symbol)

    return " > ".join(parts)


def main(chunk_size=None, overlap=None, header_prefix=True, output_path=OUTPUT_PATH):

    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(
            f"Manifest not found: {MANIFEST_PATH}"
        )

    manifest = json.loads(
        MANIFEST_PATH.read_text(encoding="utf-8")
    )

    documents = manifest["documents"]

    print(f"Manifest documents: {len(documents)}")

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    total_chunks = 0
    missing_documents = []
    empty_documents = []
    oversized_chunks = []

    chunks_by_type = {
        "doc": [],
        "code": [],
        "issue": [],
        "incident": [],
    }

    chunks_by_document = {}

    with output_path.open(
        "w",
        encoding="utf-8"
    ) as output_file:

        for document in documents:

            source_path = document["path"]
            repo = document["repo"]
            doc_type = document["type"]

            absolute_path = ROOT / source_path

            if not absolute_path.exists():
                print(f"[MISSING] {source_path}")
                missing_documents.append(source_path)
                continue

            text = read_text(absolute_path)

            if not text.strip():
                print(f"[EMPTY]   {source_path}")
                empty_documents.append(source_path)
                continue

            if chunk_size is None:
                pieces = route_chunker(source_path, doc_type, text)
            else:
                source_header = make_header(repo, source_path, enabled=header_prefix)
                content_size = chunk_size - count_tokens(source_header)
                if content_size <= overlap:
                    raise ValueError("chunk size is too small for this source header and overlap")
                pieces = [
                    {**window, "heading_path": None, "symbol": None}
                    for window in window_text_with_lines(text, content_size, overlap)
                ]

            if not pieces:
                print(f"[NO CHUNKS] {source_path}")
                empty_documents.append(source_path)
                continue

            document_chunk_count = 0

            for index, piece in enumerate(pieces):

                raw_text = piece.get(
                    "text",
                    ""
                ).strip()

                if not raw_text:
                    continue

                heading_path = piece.get(
                    "heading_path"
                )

                symbol = piece.get(
                    "symbol"
                )

                start_line = piece.get(
                    "start_line"
                )

                end_line = piece.get(
                    "end_line"
                )

                header = make_header(
                    repo,
                    source_path,
                    heading_path,
                    symbol,
                    enabled=header_prefix,
                )

                # Every chunk begins with repository/file/context.
                chunk_text = f"{header}\n\n{raw_text}" if header else raw_text
                if chunk_size is not None and count_tokens(chunk_text) > chunk_size:
                    chunk_text = truncate_tokens(chunk_text, chunk_size)
                if chunk_size is not None and start_line is not None:
                    visible_body = chunk_text[len(header):].strip() if header else chunk_text
                    end_line = start_line + visible_body.count("\n")
                pieces_to_write = [chunk_text]

                # Use the actual starting line when available.
                # Fall back to the deterministic chunk index.
                offset = (
                    start_line
                    if start_line is not None
                    else index
                )

                for window_index, window in enumerate(pieces_to_write):
                    chunk_text = window
                    content_hash = make_hash(source_path, offset + window_index, chunk_text)
                    # Chunk ID is the content-addressed hash.
                    chunk_id = content_hash
                    token_count = count_tokens(chunk_text)
                    record = {
                        "chunk_id": chunk_id,
                        "content_hash": content_hash,
                        "source_path": source_path,
                        "doc_type": doc_type,
                        "repo": repo,
                        "heading_path": heading_path,
                        "symbol": symbol,
                        "start_line": start_line,
                        "end_line": end_line,
                        "text": chunk_text,
                        "token_count": token_count,
                    }
                    output_file.write(
                    json.dumps(
                        record,
                        ensure_ascii=False
                    ) + "\n"
                )
                    total_chunks += 1
                    document_chunk_count += 1
                    chunks_by_type.setdefault(
                        doc_type,
                        []
                    ).append(token_count)
                    if token_count > 1000:
                        oversized_chunks.append({
                            "chunk_id": chunk_id,
                            "tokens": token_count,
                        })

            chunks_by_document[source_path] = (
                document_chunk_count
            )

            if document_chunk_count == 0:
                empty_documents.append(
                    source_path
                )

    print()
    print("=" * 60)
    print("CHUNKING COMPLETE")
    print("=" * 60)

    print(
        f"Manifest documents : {len(documents)}"
    )

    print(
        f"Documents chunked  : "
        f"{len(chunks_by_document)}"
    )

    print(
        f"Total chunks       : {total_chunks}"
    )

    print(
        f"Output             : {output_path}"
    )

    print()
    print("DOCUMENT COVERAGE")
    print("-" * 60)

    missing_from_output = [
        document["path"]
        for document in documents
        if chunks_by_document.get(
            document["path"],
            0
        ) == 0
    ]

    if not missing_from_output:
        print(
            "OK: Every manifest document produced "
            "at least one chunk."
        )
    else:
        print(
            f"FAIL: {len(missing_from_output)} "
            "documents produced no chunks:"
        )

        for path in missing_from_output:
            print(f"  - {path}")

    print()
    print("TOKEN STATISTICS")
    print("-" * 60)

    for doc_type, values in chunks_by_type.items():

        if not values:
            continue

        print(
            f"{doc_type:10} "
            f"count={len(values):4} "
            f"min={min(values):4} "
            f"median={statistics.median(values):6.1f} "
            f"max={max(values):4}"
        )

    print()
    print("OVERSIZED CHUNKS (>1000 TOKENS)")
    print("-" * 60)

    if not oversized_chunks:
        print("OK: None")
    else:
        print(
            f"WARN: {len(oversized_chunks)} "
            "chunks exceed 1000 tokens:"
        )

        for item in oversized_chunks[:20]:
            print(
                f"  {item['tokens']:4} "
                f"{item['chunk_id']}"
            )

    if missing_documents:
        print()
        print("MISSING FILES")
        print("-" * 60)

        for path in missing_documents:
            print(f"  - {path}")

    if empty_documents:
        print()
        print("EMPTY / NO-CHUNK FILES")
        print("-" * 60)

        for path in empty_documents:
            print(f"  - {path}")

    print()
    print("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chunk-size", type=int)
    parser.add_argument("--overlap", type=int)
    parser.add_argument("--no-header-prefix", action="store_true")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args()
    if (args.chunk_size is None) != (args.overlap is None):
        parser.error("--chunk-size and --overlap must be provided together")
    main(args.chunk_size, args.overlap, not args.no_header_prefix, args.output)
