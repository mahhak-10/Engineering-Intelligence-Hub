import csv
import json
import threading
from unittest.mock import MagicMock

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import demo
from deploy.demo.assets import verify


@pytest.fixture
def api(monkeypatch):
    token = "offline-test-only-" * 3
    monkeypatch.setenv("DEMO_BACKEND_TOKEN", token)
    return TestClient(demo.app, headers={"Authorization": f"Bearer {token}"})


@pytest.mark.parametrize("path", ["/documents/upload", "/conversations", "/docs", "/openapi.json", "/sources/example"])
def test_private_routes_unavailable(api, path):
    assert api.post(path).status_code == 404


def test_public_health_and_direct_auth():
    api = TestClient(demo.app)
    assert api.get("/health").json() == {"status": "ok"}
    assert api.post("/chat/stream", json={"question": "Hello"}).status_code == 401


@pytest.mark.parametrize("payload,status", [
    ({"question": "x" * 601}, 422), ({"question": "   "}, 422),
    ({"question": "x", "conversation_id": "other"}, 422), ({"question": "x" * 5000}, 413),
])
def test_input_rejected_before_reservation(api, monkeypatch, payload, status):
    monkeypatch.setattr(demo, "database", lambda **kw: pytest.fail("Unexpected reservation"))
    assert api.post("/chat/stream", json=payload).status_code == status


def test_chunked_body_limit(api):
    response = api.post("/chat/stream", content=iter([b"x" * 3000, b"x" * 2000]),
                        headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_quota_fail_closed(api, monkeypatch):
    monkeypatch.setattr(demo, "database", lambda **kw: False)
    response = api.post("/chat/stream", json={"question": "ok"})
    assert response.status_code == 429 and response.headers["X-EIH-Demo-Limit"] == "quota"
    def unavailable(**kwargs):
        raise RuntimeError("private diagnostic")
    monkeypatch.setattr(demo, "database", unavailable)
    response = api.post("/chat/stream", json={"question": "ok"})
    assert response.status_code == 503 and "private diagnostic" not in response.text


def test_concurrent_request_cannot_reserve_twice(api, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def reserve(**kwargs):
        entered.set()
        assert release.wait(5)
        return False
    monkeypatch.setattr(demo, "database", reserve)
    first = threading.Thread(target=api.post, args=("/chat/stream",), kwargs={"json": {"question": "first"}})
    first.start()
    try:
        assert entered.wait(5)
        response = api.post("/chat/stream", json={"question": "second"})
        assert response.status_code == 429 and response.json()["detail"] == "Busy"
        assert response.headers["X-EIH-Demo-Limit"] == "busy"
    finally:
        release.set()
        first.join(5)


def test_synthetic_stream(api, monkeypatch):
    reservations = []
    monkeypatch.setattr(demo, "database", lambda **kw: reservations.append(kw) or True)
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("LLM_API_KEY", "offline-placeholder")
    calls = []
    def respond(request):
        calls.append(json.loads(request.content))
        fragment = json.dumps({"answer": "Seven days [1].", "citations": [1], "insufficient_evidence": False})
        event = json.dumps({"choices": [{"delta": {"content": fragment}}]})
        return httpx.Response(200, text=f"data: {event}\n\ndata: [DONE]\n\n")
    state = demo.app.state
    monkeypatch.setattr(state, "encoder", MagicMock(), raising=False)
    state.encoder.embed.return_value = [[1, 0]]
    monkeypatch.setattr(state, "rows", [("demo/retention.md", "Seven days.")], raising=False)
    monkeypatch.setattr(state, "vectors", np.asarray([[1, 0]]), raising=False)
    client = demo.OpenAICompatibleClient(async_transport=httpx.MockTransport(respond), demo=True)
    monkeypatch.setattr(state, "llm", client, raising=False)
    response = api.post("/chat/stream", json={"question": "Retention?"})
    assert response.status_code == 200 and "event: final" in response.text and "event: token" in response.text
    assert reservations == [{"reserve": True}]
    assert len(calls) == 1 and calls[0]["max_completion_tokens"] == 512 and client.max_retries == 0


def test_target_and_corpus_mismatch(monkeypatch):
    monkeypatch.setenv("EIH_DB_CA_PATH", "offline.pem")
    connect = MagicMock()
    monkeypatch.setattr(demo, "_create_connection", connect)
    monkeypatch.setenv("DEMO_DATABASE_URL", "postgresql://wrong:fixture@invalid/eih_portfolio")
    with pytest.raises(RuntimeError, match="target"):
        demo.database()
    connect.assert_not_called()
    monkeypatch.setenv("DEMO_DATABASE_URL", "postgresql://eih_demo_reader:fixture@invalid/eih_portfolio")
    cur = connect.return_value.cursor.return_value
    cur.fetchone.return_value = ["eih_portfolio", "eih_demo_reader", "eih_demo_reader", False]
    with pytest.raises(RuntimeError, match="identity"):
        demo.database(reserve=True)
    connect.return_value.commit.assert_not_called()
    cur.fetchone.return_value[-1] = True
    cur.fetchall.return_value = [["private", "private fixture"]]
    with pytest.raises(RuntimeError, match="corpus"):
        demo.database()
    with demo.PASSAGES.open() as data:
        cur.fetchall.return_value = sorted([r["source"], r["text"]] for r in csv.DictReader(data))
    assert len(demo.database()) == 3


def test_modified_asset_rejected(tmp_path):
    path = tmp_path / "model.onnx"
    path.write_bytes(b"fixture")
    with pytest.raises(ValueError, match="identity mismatch"):
        verify(path, "0" * 64)
