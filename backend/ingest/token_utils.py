import os
from pathlib import Path

import tiktoken


ROOT = Path(__file__).resolve().parents[2]
TOKENIZER_CACHE = ROOT / "data" / "tokenizers"
os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(TOKENIZER_CACHE))

_encoder = tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    return len(_encoder.encode(text))


def truncate_tokens(text: str, max_tokens: int) -> str:
    tokens = _encoder.encode(text)
    return _encoder.decode(tokens[:max_tokens])


def window_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    return [window["text"] for window in window_text_with_lines(text, chunk_size, overlap)]


def window_text_with_lines(text: str, chunk_size: int, overlap: int) -> list[dict]:
    if chunk_size < 1 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("chunk_size must be positive and 0 <= overlap < chunk_size")
    tokens = _encoder.encode(text)
    if not tokens:
        return []
    stride = chunk_size - overlap
    windows = []
    for start in range(0, len(tokens), stride):
        end = min(start + chunk_size, len(tokens))
        piece = _encoder.decode(tokens[start:end]).strip()
        if not piece:
            continue
        reencoded = _encoder.encode(piece)
        while len(reencoded) > chunk_size:
            piece = _encoder.decode(reencoded[:chunk_size]).strip()
            reencoded = _encoder.encode(piece)
        start_offset = len(_encoder.decode(tokens[:start]))
        start_line = text[:start_offset].count("\n") + 1
        windows.append({
            "text": piece,
            "start_line": start_line,
            "end_line": start_line + piece.count("\n"),
        })
    return windows
