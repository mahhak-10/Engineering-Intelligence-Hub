from backend.ingest.docs import chunk_document


def test_markdown_document_creates_chunks():
    text = """# Introduction

This is an introduction.

## Installation

Install the package using pip.
"""

    chunks = chunk_document(text, ".md")

    assert chunks
    assert all(chunk["text"].strip() for chunk in chunks)


def test_markdown_heading_is_preserved():
    text = """# Introduction

Some content here.

## Installation

Install the package.
"""

    chunks = chunk_document(text, ".md")

    assert any(
        chunk["heading_path"] == "Introduction"
        for chunk in chunks
    )

    assert any(
        chunk["heading_path"] == "Introduction > Installation"
        for chunk in chunks
    )