import tiktoken

from .config import ENCODING_NAME


_encoder = tiktoken.get_encoding(ENCODING_NAME)


def count_tokens(text: str) -> int:
    return len(_encoder.encode(text))


def truncate_tokens(text: str, max_tokens: int) -> str:
    tokens = _encoder.encode(text)
    return _encoder.decode(tokens[:max_tokens])