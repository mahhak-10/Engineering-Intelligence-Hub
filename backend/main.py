
import logging
import json
import os
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.cors import CORSMiddleware

from backend.chat import (
    ChatAnswer,
    LLMError,
    LLMNotConfigured,
    OpenAICompatibleClient,
    generate_answer,
    guarded_answer,
    prepare_context,
    public_sources,
)
from backend.embedding_client import EmbeddingClient
from backend.middleware import RequestLimitsMiddleware
from backend.retrieval import get_source_chunk, search_chunks

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

embedding_client = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global embedding_client

    logger.info("Loading ONNX embedding model...")
    embedding_client = EmbeddingClient()
    logger.info("Embedding model loaded successfully.")

    try:
        yield
    finally:
        if embedding_client is not None:
            embedding_client.cache.close()
            logger.info("Embedding cache closed.")


app = FastAPI(
    title="Engineering Intelligence Hub",
    description="Search developer documentation and code using RAG.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(RequestLimitsMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
        if origin.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str | None = Field(default=None, max_length=64)
    doc_type: Literal["doc", "code", "issue", "incident"] | None = None
    source_path: str | None = Field(default=None, max_length=512)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    match_count: int = Field(default=5, ge=1, le=20)
    mode: Literal["vector", "hybrid", "keyword"] = "vector"
    debug: bool = False
    filters: SearchFilters | None = None


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal["vector", "hybrid", "keyword"] = "vector"
    top_k: int = Field(default=5, ge=1, le=10)
    filters: SearchFilters | None = None


ABSTENTION_THRESHOLDS = {"vector": 0.779509, "hybrid": 0.750467}


def chat_abstention_enabled():
    return os.getenv("CHAT_ABSTENTION_ENABLED", "false").strip().lower() in {
        "1", "true", "yes", "on"
    }


def get_llm_client():
    if os.getenv("EIH_TEST_STUB_LLM", "0") == "1":
        class RequestAwareStub:
            model_name = "test-stub"

            def complete(self, messages):
                question_and_context = messages[-1]["content"]
                abstain = "[[MOCK_ABSTAIN]]" in question_and_context
                has_source = "<SOURCE 1>" in question_and_context
                return json.dumps({
                    "answer": "Mocked insufficient evidence." if abstain else "Mocked answer [1].",
                    "citations": [1] if has_source and not abstain else [],
                    "insufficient_evidence": abstain,
                })

        return RequestAwareStub()
    return OpenAICompatibleClient()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/sources/{chunk_id}")
def source(chunk_id: str):
    try:
        row = get_source_chunk(chunk_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Source lookup failed")
        raise HTTPException(status_code=500, detail="Source lookup failed") from exc
    if row is None:
        raise HTTPException(status_code=404, detail="Source chunk not found")
    return {
        "id": row["chunk_id"],
        "path": row["source_path"],
        "repo": row["repo"],
        "type": row["doc_type"],
        "heading": row["heading_path"],
        "symbol": row["symbol"],
        "start_line": row["start_line"],
        "end_line": row["end_line"],
        "text": row["text"],
    }


@app.post("/search")
def search(request: SearchRequest):
    if embedding_client is None and request.mode != "keyword":
        raise HTTPException(
            status_code=503,
            detail="Embedding model is not ready.",
        )

    try:
        results = search_chunks(
            request.query,
            request.match_count,
            embedding_client,
            mode=request.mode,
            filters=request.filters.model_dump(exclude_none=True) if request.filters else {},
        )

        response = {
            "query": request.query,
            "count": len(results),
            "results": results,
        }
        if request.debug:
            response["debug"] = {
                "mode": request.mode,
                "text_search_config": (
                    "simple"
                    if request.mode == "keyword"
                    else ("english" if request.mode == "hybrid" else None)
                ),
                "filters": request.filters.model_dump(exclude_none=True) if request.filters else {},
            }
        return response

    except Exception as exc:
        logger.exception("Search failed")
        raise HTTPException(
            status_code=500,
            detail="Search failed. Check the backend terminal for details.",
        ) from exc


@app.post("/chat")
def chat(request: ChatRequest):
    if embedding_client is None and request.mode != "keyword":
        raise HTTPException(status_code=503, detail="Embedding model is not ready.")
    started = time.perf_counter()
    try:
        retrieved = search_chunks(
            request.question,
            request.top_k,
            embedding_client,
            mode=request.mode,
            filters=request.filters.model_dump(exclude_none=True) if request.filters else {},
        )
        context_rows, context_truncated = prepare_context(retrieved)
        threshold = ABSTENTION_THRESHOLDS.get(request.mode)
        top_score = float(retrieved[0]["similarity"]) if retrieved else None
        abstention_enabled = chat_abstention_enabled()
        threshold_rejected = bool(
            abstention_enabled
            and threshold is not None
            and (top_score is None or top_score < threshold)
        )
        if threshold_rejected:
            answer = ChatAnswer(
                answer="The retrieved evidence is below the configured confidence threshold.",
                citations=[],
                insufficient_evidence=True,
            )
            model_insufficient = None
        else:
            raw_answer = generate_answer(
                get_llm_client(), request.question, context_rows
            )
            model_insufficient = raw_answer.insufficient_evidence
            answer = guarded_answer(raw_answer, len(context_rows))
        return {
            "answer": answer.answer,
            "citations": answer.citations,
            "insufficient_evidence": answer.insufficient_evidence,
            "sources": public_sources(context_rows),
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "context_truncated": context_truncated,
            "abstention": {
                "enabled": abstention_enabled,
                "threshold": threshold,
                "top_score": top_score,
                "threshold_rejected": threshold_rejected,
                "model_insufficient_evidence": model_insufficient,
                "final_abstained": answer.insufficient_evidence,
            },
            "config": {
                "mode": request.mode,
                "top_k": request.top_k,
                "filters": request.filters.model_dump(exclude_none=True) if request.filters else {},
                "model": get_llm_model_name(),
            },
        }
    except LLMNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMError as exc:
        logger.exception("Chat generation failed")
        raise HTTPException(status_code=502, detail="Chat generation failed") from exc
    except Exception as exc:
        logger.exception("Chat request failed")
        raise HTTPException(status_code=500, detail="Chat request failed") from exc


def encode_chat_events(payload, token_size=24):
    """Encode a completed answer as ordered SSE text fragments plus metadata."""
    answer = payload["answer"]
    for offset in range(0, len(answer), token_size):
        token = answer[offset:offset + token_size]
        yield f"event: token\ndata: {json.dumps({'token': token}, ensure_ascii=False)}\n\n"
    final = {key: value for key, value in payload.items() if key != "answer"}
    yield f"event: final\ndata: {json.dumps(final, ensure_ascii=False)}\n\n"


@app.post("/chat/stream")
def chat_stream(request: ChatRequest):
    """SSE-compatible chat response. Non-streaming /chat remains unchanged."""
    try:
        payload = chat(request)
    except HTTPException as exc:
        detail = exc.detail
        def error_event():
            yield f"event: error\ndata: {json.dumps({'detail': detail})}\n\n"
        return StreamingResponse(error_event(), media_type="text/event-stream", status_code=exc.status_code)
    return StreamingResponse(
        encode_chat_events(payload),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def get_llm_model_name():
    if os.getenv("EIH_TEST_STUB_LLM", "0") == "1":
        return "test-stub"
    return os.getenv("LLM_MODEL", "gpt-4o-mini")
