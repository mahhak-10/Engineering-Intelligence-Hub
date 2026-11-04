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
