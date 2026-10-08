from backend.ingest.issues import chunk_issue


def test_incident_creates_chunks():
    text = """# Requests Timeout Incident

Requests started timing out under load.

## Root Cause

The downstream service became slow.

## Resolution

The connection pool was adjusted.
"""

    chunks = chunk_issue(
        text,
        "knowledge_base/incidents/requests-timeout-incident.md"
    )

    assert chunks
    assert all(chunk["text"].strip() for chunk in chunks)


def test_incident_contains_title():
    text = """# Requests Timeout Incident

Requests started timing out.
"""

    chunks = chunk_issue(
        text,
        "knowledge_base/incidents/requests-timeout-incident.md"
    )

    assert any(
        "Requests Timeout Incident" in chunk["text"]
        for chunk in chunks
    )