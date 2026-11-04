"""HTTP-level smoke checks for the API; targets a running local uvicorn server."""
import os
import sys

import httpx

BASE_URL = os.getenv("EIH_API_URL", "http://127.0.0.1:8765")


def check(condition, label):
    if not condition:
        raise AssertionError(label)
    print(f"PASS {label}")


def main():
    with httpx.Client(base_url=BASE_URL, timeout=90) as client:
        response = client.get("/health")
        check(response.status_code == 200 and response.json()["status"] == "ok", "/health")

        for mode in ("vector", "hybrid", "keyword"):
            response = client.post("/search", json={
                "query": "How does Requests raise_for_status work?",
                "match_count": 3,
                "mode": mode,
            })
            check(response.status_code == 200, f"/search mode={mode}")
            payload = response.json()
            check(all(k in payload for k in ("query", "count", "results")), f"/search response shape {mode}")
            check(
                not payload["results"] or all(
                    k in payload["results"][0]
                    for k in ("chunk_id", "source_path", "doc_type", "repo", "text", "similarity")
                ),
                f"/search source metadata {mode}",
            )

        filtered = client.post("/search", json={
            "query": "timeout",
            "match_count": 2,
            "mode": "keyword",
            "filters": {"repo": "requests", "doc_type": "doc"},
            "debug": True,
        })
        check(filtered.status_code == 200, "/search filters and debug")
        check(filtered.json()["debug"]["text_search_config"] == "simple", "keyword debug config")
        check(all(x["repo"] == "requests" for x in filtered.json()["results"]), "filtered result repo")

        check(client.post("/search", json={"query": ""}).status_code == 422, "empty query validation")
        check(client.post("/search", json={"query": "x", "mode": "invalid"}).status_code == 422, "invalid mode validation")
        check(client.post("/chat", json={"question": "x", "top_k": 0}).status_code == 422, "bad top_k validation")

        chat = client.post("/chat", json={
            "question": "How does Requests raise_for_status work?",
            "mode": "keyword",
            "top_k": 3,
        })
        check(chat.status_code == 200, "/chat mocked happy path")
        chat_data = chat.json()
        check(chat_data["answer"] == "Mocked answer [1].", "/chat answer")
        check(all(1 <= i <= len(chat_data["sources"]) for i in chat_data["citations"]), "citation guard maps citations")

        abstain = client.post("/chat", json={
            "question": "[[MOCK_ABSTAIN]] This has no evidence.",
            "mode": "keyword",
            "top_k": 3,
        })
        check(abstain.status_code == 200 and abstain.json()["insufficient_evidence"], "/chat model abstain path")

        stream = client.post("/chat/stream", json={
            "question": "How does Requests raise_for_status work?",
            "mode": "keyword", "top_k": 3,
        })
        check(stream.status_code == 200, "/chat/stream status")
        check("event: token" in stream.text and "event: final" in stream.text, "/chat/stream token then final events")
        check(stream.text.index("event: token") < stream.text.index("event: final"), "/chat/stream event order")

        source_id = "f2ca869c4424a5b7d06c63d0f1deeee1cb110a99d39eb91f6d9dac60ddf4f48c"
        source = client.get(f"/sources/{source_id}")
        check(source.status_code == 200, "/sources/{id}")
        check(all(key in source.json() for key in ("text", "path", "repo", "type", "id")), "/sources/{id} full metadata")
        check(client.get("/sources/not-a-valid-id").status_code == 422, "/sources/{id} validates id")

        oversized = client.post("/search", content=b"{" + b" " * 40000 + b"}", headers={"Content-Type": "application/json"})
        check(oversized.status_code == 413, "oversized request body")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        raise
