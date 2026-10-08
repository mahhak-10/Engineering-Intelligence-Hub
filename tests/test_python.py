from backend.ingest.python_code import chunk_python


def test_python_code_creates_chunks():
    text = """def hello():
    return "hello"

def goodbye():
    return "goodbye"
"""

    chunks = chunk_python(text)

    assert chunks
    assert all(chunk["text"].strip() for chunk in chunks)


def test_python_symbol_is_preserved():
    text = """def hello():
    return "hello"
"""

    chunks = chunk_python(text)

    assert any(
        chunk.get("symbol") == "hello"
        for chunk in chunks
    )