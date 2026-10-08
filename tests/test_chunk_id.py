from scripts.build_chunks import make_hash


def test_chunk_id_is_deterministic():
    source_path = "knowledge_base/requests_corpus/docs/quickstart.rst"
    offset = 10
    content = "Requests timeout documentation."

    first = make_hash(source_path, offset, content)
    second = make_hash(source_path, offset, content)

    assert first == second
    assert len(first) == 64