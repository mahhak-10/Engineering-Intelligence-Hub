from scripts.build_chunks import make_hash
from scripts.build_chunks import make_header
from backend.ingest.token_utils import count_tokens, window_text


def test_chunk_id_is_deterministic():
    source_path = "knowledge_base/requests_corpus/docs/quickstart.rst"
    offset = 10
    content = "Requests timeout documentation."

    first = make_hash(source_path, offset, content)
    second = make_hash(source_path, offset, content)

    assert first == second
    assert len(first) == 64


def test_token_windows_respect_size_and_overlap():
    windows = window_text("one two three four five six", chunk_size=4, overlap=1)
    assert len(windows) > 1
    assert all(count_tokens(window) <= 4 for window in windows)


def test_header_prefix_can_be_disabled():
    assert make_header("repo", "src/file.py", symbol="run", enabled=False) == ""
