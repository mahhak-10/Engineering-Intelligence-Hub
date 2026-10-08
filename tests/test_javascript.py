from backend.ingest.javascript import chunk_javascript


def test_javascript_code_creates_chunks():
    text = """
function hello() {
    return "hello";
}

function goodbye() {
    return "goodbye";
}
"""

    chunks = chunk_javascript(
        text,
        "example.js"
    )

    assert chunks
    assert all(chunk["text"].strip() for chunk in chunks)


def test_javascript_symbol_is_preserved():
    text = """
function hello() {
    return "hello";
}
"""

    chunks = chunk_javascript(
        text,
        "example.js"
    )

    assert any(
        chunk.get("symbol") == "hello"
        for chunk in chunks
    )