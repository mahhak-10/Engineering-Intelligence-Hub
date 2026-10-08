from backend.ingest.issues import chunk_issue


def test_issue_creates_chunks():
    text = """# Connection Problem

Requests fails to connect.

## Environment

Python 3.12.

## Expected Behavior

The request should succeed.
"""

    chunks = chunk_issue(
        text,
        "knowledge_base/issues/requests/requests-issue-123.md"
    )

    assert chunks
    assert all(chunk["text"].strip() for chunk in chunks)


def test_issue_contains_issue_context():
    text = """# Connection Problem

Requests fails to connect.
"""

    chunks = chunk_issue(
        text,
        "knowledge_base/issues/requests/requests-issue-123.md"
    )

    assert any(
        "Issue: 123" in chunk["text"]
        for chunk in chunks
    )