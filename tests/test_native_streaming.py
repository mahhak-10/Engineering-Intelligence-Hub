"""Offline regression coverage for native OpenAI-compatible streaming."""

import asyncio
import json

import httpx
import pytest

from backend import main
from backend import chat
from backend.chat import LLMError, OpenAICompatibleClient


def _sse(*events):
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"


def _delta(content):
    return {"choices": [{"delta": {"content": content}}]}


def _client(handler):
    client = OpenAICompatibleClient.__new__(OpenAICompatibleClient)
    client.api_key = "offline-test-key"
    client.base_url = "https://provider.invalid/v1"
    client.model_name = "offline-test-model"
    client.timeout_seconds = 0.2
    client.stream_total_timeout_seconds = 120.0
    client.max_retries = 1
    client.async_transport = httpx.MockTransport(handler)
    return client


async def _collect(provider):
    return [item async for item in provider.stream_complete([])]


class _FailAfterBytes(httpx.AsyncByteStream):
    def __init__(self, content, error):
        self.content = content
        self.error = error
        self.closed = False

    async def __aiter__(self):
        yield self.content
        raise self.error

    async def aclose(self):
        self.closed = True


class _BlockAfterBytes(httpx.AsyncByteStream):
    def __init__(self, content):
        self.content = content
        self.closed = False
        self.block = asyncio.Event()

    async def __aiter__(self):
        yield self.content
        await self.block.wait()

    async def aclose(self):
        self.closed = True


class _ClockAdvancingStream(httpx.AsyncByteStream):
    def __init__(self, events, clock, advance_before_event=None):
        self.events = iter(events)
        self.clock = clock
        self.advance_before_event = advance_before_event
        self.closed = False

    async def __aiter__(self):
        for index, event in enumerate(self.events):
            if index == self.advance_before_event:
                self.clock[0] = 2.0
            yield f"data: {json.dumps(event)}\n\n".encode()

    async def aclose(self):
        self.closed = True


@pytest.mark.anyio
async def test_native_stream_parses_multiple_deltas_ignores_empty_and_stops_at_done():
    calls = []

    async def handler(request):
        calls.append(request)
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, text=_sse(_delta("first "), _delta(""), _delta("second")))

    assert await _collect(_client(handler)) == ["first ", "second"]
    assert len(calls) == 1


@pytest.mark.anyio
async def test_native_stream_timeout_configuration_covers_httpx_phases_not_total_duration():
    observed_timeout = None

    async def handler(request):
        nonlocal observed_timeout
        observed_timeout = request.extensions["timeout"]
        return httpx.Response(200, text=_sse(_delta("ok")))

    await _collect(_client(handler))

    assert observed_timeout == {
        "connect": 0.2,
        "read": 0.2,
        "write": 0.2,
        "pool": 0.2,
    }
    assert "total" not in observed_timeout


def test_native_stream_total_timeout_is_configurable_and_defaults_to_120(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "offline-test-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_STREAM_TOTAL_TIMEOUT_SECONDS", raising=False)
    assert OpenAICompatibleClient().stream_total_timeout_seconds == 120

    monkeypatch.setenv("LLM_STREAM_TOTAL_TIMEOUT_SECONDS", "17.5")
    assert OpenAICompatibleClient().stream_total_timeout_seconds == 17.5


@pytest.mark.anyio
async def test_native_stream_total_deadline_expires_before_first_content_and_closes(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(chat, "_monotonic", lambda: clock[0])
    stream = _ClockAdvancingStream([_delta("late")], clock, advance_before_event=0)
    calls = 0

    async def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=stream)

    provider = _client(handler)
    provider.stream_total_timeout_seconds = 1.0
    with pytest.raises(LLMError, match="total time limit"):
        await _collect(provider)

    assert calls == 1
    assert stream.closed


@pytest.mark.anyio
async def test_native_stream_total_deadline_expires_after_partial_content(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(chat, "_monotonic", lambda: clock[0])
    stream = _ClockAdvancingStream(
        [_delta("partial"), _delta("too late")], clock, advance_before_event=1
    )

    async def handler(_request):
        return httpx.Response(200, stream=stream)

    provider = _client(handler)
    provider.stream_total_timeout_seconds = 1.0
    output = []
    with pytest.raises(LLMError, match="total time limit"):
        async for item in provider.stream_complete([]):
            output.append(item)

    assert output == ["partial"]
    assert stream.closed


@pytest.mark.anyio
async def test_native_stream_repeated_non_content_events_cannot_extend_deadline(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(chat, "_monotonic", lambda: clock[0])
    events = [
        {"choices": [{"delta": {"role": "assistant"}}]},
        {"choices": [{"delta": {"role": "assistant"}}]},
        _delta("late"),
    ]
    stream = _ClockAdvancingStream(events, clock, advance_before_event=2)

    async def handler(_request):
        return httpx.Response(200, stream=stream)

    provider = _client(handler)
    provider.stream_total_timeout_seconds = 1.0
    with pytest.raises(LLMError, match="total time limit"):
        await _collect(provider)

    assert stream.closed


@pytest.mark.anyio
async def test_native_stream_retry_attempts_share_one_total_deadline(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(chat, "_monotonic", lambda: clock[0])
    calls = 0

    async def handler(_request):
        nonlocal calls
        calls += 1
        clock[0] = 2.0
        raise httpx.ConnectError("offline connection failure")

    provider = _client(handler)
    provider.stream_total_timeout_seconds = 1.0
    with pytest.raises(LLMError, match="total time limit"):
        await _collect(provider)

    assert calls == 1


@pytest.mark.anyio
async def test_native_stream_completes_successfully_before_total_deadline(monkeypatch):
    clock = [0.25]
    monkeypatch.setattr(chat, "_monotonic", lambda: clock[0])

    async def handler(_request):
        return httpx.Response(200, text=_sse(_delta("complete")))

    provider = _client(handler)
    provider.stream_total_timeout_seconds = 1.0
    assert await _collect(provider) == ["complete"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "body",
    [
        "data: {not-json}\n\n",
        'data: {"choices": []}\n\n',
        'data: {"choices": [{"delta": null}]}\n\n',
    ],
    ids=["malformed-json", "empty-choices", "unexpected-delta"],
)
async def test_native_stream_rejects_malformed_or_unexpected_events(body):
    async def handler(_request):
        return httpx.Response(200, text=body)

    with pytest.raises(LLMError, match="invalid event"):
        await _collect(_client(handler))


@pytest.mark.anyio
async def test_native_stream_rejects_non_success_status_without_retry():
    calls = 0

    async def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="offline provider failure")

    with pytest.raises(LLMError, match="rejected"):
        await _collect(_client(handler))
    assert calls == 1


@pytest.mark.anyio
@pytest.mark.parametrize("error", [httpx.ReadTimeout("offline"), httpx.ConnectError("offline")])
async def test_native_stream_retries_transport_failure_before_content(error):
    calls = 0

    async def handler(_request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise error
        return httpx.Response(200, text=_sse(_delta("answer")))

    assert await _collect(_client(handler)) == ["answer"]
    assert calls == 2


@pytest.mark.anyio
@pytest.mark.parametrize("error", [httpx.ReadTimeout("offline"), httpx.ConnectError("offline")])
async def test_native_stream_does_not_retry_transport_failure_after_content(error):
    calls = 0
    stream = _FailAfterBytes(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n', error)

    async def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=stream)

    with pytest.raises(LLMError, match="stream failed"):
        await _collect(_client(handler))
    assert calls == 1
    assert stream.closed


@pytest.mark.anyio
async def test_native_stream_stall_between_chunks_keeps_partial_output_without_retry():
    calls = 0
    stream = _FailAfterBytes(
        b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n',
        httpx.ReadTimeout("offline stall between chunks"),
    )

    async def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=stream)

    output = []
    with pytest.raises(LLMError, match="stream failed"):
        async for item in _client(handler).stream_complete([]):
            output.append(item)

    assert output == ["partial"]
    assert calls == 1
    assert stream.closed


@pytest.mark.anyio
async def test_native_stream_explicit_cancellation_closes_upstream_iterator():
    stream = _BlockAfterBytes(
        b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
    )

    async def handler(_request):
        return httpx.Response(200, stream=stream)

    provider_stream = _client(handler).stream_complete([])
    assert await anext(provider_stream) == "partial"
    await provider_stream.aclose()

    assert stream.closed


@pytest.mark.anyio
async def test_native_stream_ignores_repeated_non_content_events_without_duplicate_output():
    events = [
        {"choices": [{"delta": {"role": "assistant"}}]}
        for _ in range(50)
    ]
    events.append(_delta("answer"))

    async def handler(_request):
        return httpx.Response(200, text=_sse(*events))

    assert await _collect(_client(handler)) == ["answer"]


@pytest.mark.anyio
@pytest.mark.parametrize("after_content", [False, True], ids=["before-content", "after-content"])
async def test_native_stream_normalizes_remote_protocol_error_without_replay(after_content):
    calls = 0
    content = b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n' if after_content else b""
    stream = _FailAfterBytes(content, httpx.RemoteProtocolError("offline protocol failure"))

    async def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=stream)

    # The adapter contract should normalize transport failures and never replay
    # a generation after bytes from the provider have been consumed.
    with pytest.raises(LLMError, match="stream failed"):
        await _collect(_client(handler))
    assert calls == 1


def _configure_native_endpoint(monkeypatch, provider):
    monkeypatch.setenv("EIH_TEST_STUB_LLM", "0")
    monkeypatch.setenv("CHAT_ABSTENTION_ENABLED", "false")
    monkeypatch.setenv("LLM_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "offline-test-model")
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *_args, **_kwargs: [{
        "chunk_id": "chunk-1", "source_path": "src/module.py", "doc_type": "code",
        "repo": "fixture", "heading_path": "Module", "start_line": 1,
        "end_line": 2, "similarity": 0.95, "text": "Supported fact.",
    }])
    monkeypatch.setattr(main, "get_llm_client", lambda: provider)
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: "conversation-fixture")
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    saved = []
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: saved.append(args))
    return saved


def _payloads(frames, event_name):
    found = []
    for frame in frames:
        if frame.startswith(f"event: {event_name}"):
            data = next(line[6:] for line in frame.splitlines() if line.startswith("data: "))
            found.append(json.loads(data))
    return found


@pytest.mark.anyio
async def test_native_stream_endpoint_emits_guarded_final_and_persists_mode_and_evidence(monkeypatch):
    class Provider:
        model_name = "offline-test-model"

        async def stream_complete(self, _messages):
            yield json.dumps({
                "answer": "Supported [1] and unsupported [8].",
                "citations": [1, 8],
                "insufficient_evidence": False,
            })

    saved = _configure_native_endpoint(monkeypatch, Provider())
    response = await main.chat_stream(main.ChatRequest(question="What is supported?", mode="keyword_or"))
    frames = [part async for part in response.body_iterator]
    tokens = [payload["token"] for payload in _payloads(frames, "token")]
    final = _payloads(frames, "final")[0]

    assert "".join(tokens) == "Supported [1] and unsupported [8]."
    assert final["citations"] == [1]
    assert final["insufficient_evidence"] is True
    assert final["config"]["mode"] == "keyword_or"
    assert final["sources"][0]["id"] == "chunk-1"
    assert saved[0][-2:] == ("keyword_or", True)


@pytest.mark.anyio
async def test_native_stream_endpoint_corrects_malformed_completed_json(monkeypatch):
    class Provider:
        model_name = "offline-test-model"

        def __init__(self):
            self.corrections = []

        async def stream_complete(self, _messages):
            yield '{"answer":"unfinished'

        def complete(self, messages):
            self.corrections.append(messages)
            return json.dumps({"answer": "Corrected [1].", "citations": [1], "insufficient_evidence": False})

    provider = Provider()
    saved = _configure_native_endpoint(monkeypatch, provider)
    response = await main.chat_stream(main.ChatRequest(question="Question?", mode="keyword_identifier"))
    frames = [part async for part in response.body_iterator]

    assert len(provider.corrections) == 1
    assert len(_payloads(frames, "reset")) == 1
    assert _payloads(frames, "final")[0]["config"]["mode"] == "keyword_identifier"
    assert saved[0][2] == "Corrected [1]."


@pytest.mark.anyio
async def test_native_stream_provider_failure_does_not_persist_partial_answer(monkeypatch):
    class Provider:
        model_name = "offline-test-model"

        async def stream_complete(self, _messages):
            yield '{"answer":"incomplete'
            raise LLMError("offline provider failure")

    saved = _configure_native_endpoint(monkeypatch, Provider())
    response = await main.chat_stream(main.ChatRequest(question="Question?", mode="keyword_or"))
    frames = [part async for part in response.body_iterator]

    assert _payloads(frames, "error") == [{"detail": "Chat generation failed"}]
    assert _payloads(frames, "final") == []
    assert saved == []


@pytest.mark.anyio
async def test_asgi_disconnect_cancels_native_stream_without_saving_exchange(monkeypatch):
    """Exercise Starlette's ASGI disconnect branch without a network socket."""
    import anyio

    closed = anyio.Event()
    token_sent = anyio.Event()
    saved = []

    class Provider:
        model_name = "offline-test-model"

        async def stream_complete(self, _messages):
            try:
                yield '{"answer":"partial'
                await anyio.sleep_forever()
            finally:
                closed.set()

    _configure_native_endpoint(monkeypatch, Provider())
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: saved.append(args))
    response = await main.chat_stream(main.ChatRequest(question="Question?", mode="keyword_or"))
    request_delivered = False

    async def receive():
        nonlocal request_delivered
        if not request_delivered:
            request_delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await token_sent.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body"):
            token_sent.set()

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": "/chat/stream", "raw_path": b"/chat/stream", "query_string": b"",
        "headers": [], "client": ("test", 1), "server": ("test", 80),
    }
    await response(scope, receive, send)
    await asyncio.sleep(0)

    assert closed.is_set()
    assert saved == []
