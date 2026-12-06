
import logging
import json
import os
import re
import asyncio
import time
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlparse
from uuid import UUID

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.middleware.cors import CORSMiddleware

from backend.chat import (
    ChatAnswer,
    LLMError,
    LLMNotConfigured,
    OpenAICompatibleClient,
    build_prompt,
    generate_answer,
    guarded_answer,
    parse_answer,
    prepare_context,
    public_sources,
    rewrite_followup,
)
from backend.embedding_client import EmbeddingClient
from backend.middleware import RequestLimitsMiddleware
from backend.retrieval import KEYWORD_MODES, finite_similarity, get_source_chunk, search_chunks
from backend import history as history_store
from backend import library as document_library
from backend import filter_options as source_filter_options

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Keep filter fields bounded while allowing realistic long indexed names. The
# combined limits leave room within the existing 32 KiB request-body ceiling,
# including multi-byte and escaped Unicode values in typical chat requests.
MAX_REPOSITORY_FILTER_LENGTH = 1024
MAX_SOURCE_PATH_FILTER_LENGTH = 4096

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
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # These bounds are shared by search and chat filter payloads. Discovery
    # still returns exact stored values; the frontend marks values above the
    # bounds as unavailable instead of offering a request that will be rejected.
    repo: str | None = Field(default=None, max_length=MAX_REPOSITORY_FILTER_LENGTH)
    doc_type: Literal["doc", "code", "issue", "incident"] | None = None
    source_path: str | None = Field(default=None, max_length=MAX_SOURCE_PATH_FILTER_LENGTH)

    @field_validator("repo", "source_path")
    @classmethod
    def reject_blank_filter_values(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Filter values must not be blank")
        return value


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    match_count: int = Field(default=5, ge=1, le=20)
    mode: Literal[
        "vector", "hybrid", "keyword", "keyword_or",
        "keyword_identifier", "keyword_combined",
    ] = "vector"
    debug: bool = False
    filters: SearchFilters | None = None


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal[
        "vector", "hybrid", "keyword", "keyword_or",
        "keyword_identifier", "keyword_combined",
    ] = "vector"
    top_k: int = Field(default=5, ge=1, le=10)
    filters: SearchFilters | None = None
    conversation_id: UUID | None = None


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=120)


ABSTENTION_THRESHOLDS = {"vector": 0.779509, "hybrid": 0.750467}
SIMILARITY_THRESHOLD_ABSTENTION_MESSAGE = (
    "The retrieved evidence did not meet the configured retrieval similarity threshold."
)
SCOPED_NO_HIT_ANSWER = (
    "No matching evidence was found within the selected source filters. "
    "Try changing or clearing the filters to broaden your search."
)


def _scoped_no_hit_answer(filters, retrieved):
    """Return deterministic abstention only for a successful empty scoped search."""
    if filters and not retrieved:
        return ChatAnswer(
            answer=SCOPED_NO_HIT_ANSWER,
            citations=[],
            insufficient_evidence=True,
        )
    return None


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


def _validate_discovery_text(name: str, value: str | None):
    if value is not None and not value.strip():
        raise HTTPException(status_code=422, detail=f"{name} must not be blank")
    return value


def _reject_repeated_discovery_parameters(request: Request, names: tuple[str, ...]):
    for name in names:
        if len(request.query_params.getlist(name)) > 1:
            raise HTTPException(status_code=422, detail=f"{name} must be supplied once")


@app.get(
    "/filter-options/repos",
    description=(
        "Distinct repositories in the searchable chunk corpus. Cursor pagination is not a "
        "database snapshot; reset the cursor whenever search or scope changes."
    ),
)
def filter_option_repositories(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(
        default=None,
        min_length=1,
        description="Last returned repository value; not length-capped to preserve stored text keys.",
    ),
    search: str | None = Query(default=None, min_length=1, max_length=128),
):
    _reject_repeated_discovery_parameters(request, ("limit", "cursor", "search"))
    cursor = _validate_discovery_text("cursor", cursor)
    search = _validate_discovery_text("search", search)
    try:
        return source_filter_options.list_repositories(
            limit=limit, cursor_value=cursor, search=search
        )
    except Exception as exc:
        logger.exception("Repository filter option discovery failed")
        raise HTTPException(
            status_code=500, detail="Repository filter options could not be loaded"
        ) from exc


@app.get(
    "/filter-options/paths",
    description=(
        "Distinct source paths in the searchable chunk corpus. Cursor pagination is not a "
        "database snapshot; reset the cursor whenever search or scope changes."
    ),
)
def filter_option_paths(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(
        default=None,
        min_length=1,
        description="Last returned source path; not length-capped to preserve stored text keys.",
    ),
    search: str | None = Query(default=None, min_length=1, max_length=128),
    repo: str | None = Query(default=None, min_length=1, max_length=MAX_REPOSITORY_FILTER_LENGTH),
    doc_type: Literal["doc", "code", "issue", "incident"] | None = None,
):
    _reject_repeated_discovery_parameters(
        request, ("limit", "cursor", "search", "repo", "doc_type")
    )
    cursor = _validate_discovery_text("cursor", cursor)
    search = _validate_discovery_text("search", search)
    repo = _validate_discovery_text("repo", repo)
    try:
        return source_filter_options.list_source_paths(
            limit=limit,
            cursor_value=cursor,
            search=search,
            repo=repo,
            doc_type=doc_type,
        )
    except Exception as exc:
        logger.exception("Source path filter option discovery failed")
        raise HTTPException(
            status_code=500, detail="Source path filter options could not be loaded"
        ) from exc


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
        "page_number": row.get("page_number"),
    }


def _index_uploaded(document_id, source_path, payload, suffix):
    try:
        document_library.index_document(document_id, source_path, payload, suffix, embedding_client)
    except Exception:
        logger.exception("Document indexing failed for id=%s", document_id)


@app.post("/documents/upload", status_code=202)
async def upload_document(request: Request, background_tasks: BackgroundTasks):
    try:
        raw_body = bytearray()
        async for block in request.stream():
            raw_body.extend(block)
            if len(raw_body) > document_library.MAX_UPLOAD_BYTES + 65536:
                raise HTTPException(status_code=413, detail="Upload request exceeds the size limit.")
        filename, suffix, media_type, payload = document_library.parse_multipart_upload(
            request.headers.get("content-type", ""), bytes(raw_body)
        )
        if embedding_client is None:
            raise HTTPException(status_code=503, detail="Embedding model is not ready.")
        doc = document_library.create_document(filename, payload, media_type)
        if not doc["duplicate"]:
            background_tasks.add_task(_index_uploaded, doc["id"], doc["source_path"], payload, suffix)
        return {"id": doc["id"], "status": doc["status"], "duplicate": doc["duplicate"]}
    except document_library.UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/documents")
def documents():
    try:
        return {"documents": document_library.list_documents()}
    except Exception as exc:
        logger.exception("Document listing failed")
        raise HTTPException(status_code=500, detail="Document listing failed") from exc


@app.get("/documents/{document_id}")
def document_status(document_id: str):
    try:
        import uuid
        value = document_library.document_status(str(uuid.UUID(document_id)))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid document id") from exc
    if value is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return value


@app.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: str):
    try:
        import uuid
        deleted = document_library.delete_document(str(uuid.UUID(document_id)))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid document id") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")
    return None


@app.get("/conversations")
def conversations():
    return {"conversations": history_store.list_conversations()}


@app.get("/conversations/{conversation_id}")
def conversation_messages(conversation_id: str):
    import uuid
    from backend.db import get_connection
    try:
        conversation_id = str(uuid.UUID(conversation_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid conversation id") from exc
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("SELECT id, role, content, citations, latency_ms, created_at FROM public.messages WHERE conversation_id=%s ORDER BY created_at, id", (conversation_id,))
        rows = [dict(zip((d[0] for d in cur.description), r)) for r in cur.fetchall()]
        return {"conversation_id": conversation_id, "messages": rows}
    finally:
        cur.close(); conn.close()


@app.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, request: ConversationRename):
    import uuid
    try: conversation_id = str(uuid.UUID(conversation_id))
    except ValueError as exc: raise HTTPException(status_code=422, detail="Invalid conversation id") from exc
    if not history_store.rename_conversation(conversation_id, request.title):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"id": conversation_id, "title": request.title[:120]}


@app.delete("/conversations/{conversation_id}", status_code=204)
def remove_conversation(conversation_id: str):
    import uuid
    try: conversation_id = str(uuid.UUID(conversation_id))
    except ValueError as exc: raise HTTPException(status_code=422, detail="Invalid conversation id") from exc
    if not history_store.delete_conversation(conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return None


@app.post("/search")
def search(request: SearchRequest):
    if embedding_client is None and request.mode not in KEYWORD_MODES:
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
                    if request.mode in KEYWORD_MODES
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
    if embedding_client is None and request.mode not in KEYWORD_MODES:
        raise HTTPException(status_code=503, detail="Embedding model is not ready.")
    started = time.perf_counter()
    try:
        conversation_id = history_store.ensure_conversation(request.conversation_id, request.question)
        history = history_store.get_history(conversation_id)
        effective_question = rewrite_followup(get_llm_client(), request.question, history) if history else request.question
        applied_filters = request.filters.model_dump(exclude_none=True) if request.filters else {}
        retrieved = search_chunks(
            effective_question,
            request.top_k,
            embedding_client,
            mode=request.mode,
            filters=applied_filters,
        )
        context_rows, context_truncated = prepare_context(retrieved)
        threshold = ABSTENTION_THRESHOLDS.get(request.mode)
        top_score = finite_similarity(retrieved[0].get("similarity")) if retrieved else None
        abstention_enabled = chat_abstention_enabled()
        scoped_no_hit = _scoped_no_hit_answer(applied_filters, retrieved)
        threshold_rejected = bool(
            scoped_no_hit is None
            and abstention_enabled
            and threshold is not None
            and (top_score is None or top_score < threshold)
        )
        if scoped_no_hit is not None:
            answer = scoped_no_hit
            model_insufficient = None
        elif threshold_rejected:
            answer = ChatAnswer(
                answer=SIMILARITY_THRESHOLD_ABSTENTION_MESSAGE,
                citations=[],
                insufficient_evidence=True,
            )
            model_insufficient = None
        else:
            raw_answer = generate_answer(
                get_llm_client(), effective_question, context_rows
            )
            model_insufficient = raw_answer.insufficient_evidence
            answer = guarded_answer(raw_answer, len(context_rows))
        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        history_store.save_exchange(
            conversation_id, request.question, answer.answer, answer.citations,
            public_sources(context_rows, request.mode), int(latency_ms), request.mode,
            answer.insufficient_evidence, filters=applied_filters,
        )
        return {
            "answer": answer.answer,
            "citations": answer.citations,
            "insufficient_evidence": answer.insufficient_evidence,
            "sources": public_sources(context_rows, request.mode),
            "latency_ms": latency_ms,
            "conversation_id": conversation_id,
            "rewritten_query": effective_question if effective_question != request.question else None,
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
                "filters": applied_filters,
                "provider": get_llm_provider_name(),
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


def _partial_json_answer(raw, already_emitted=""):
    """Decode the available prefix of the JSON answer string while it streams."""
    marker = re.search(r'"answer"\s*:\s*"', raw)
    if not marker:
        return already_emitted
    start = marker.end()
    escaped = False
    end = len(raw)
    closed = False
    for index in range(start, len(raw)):
        character = raw[index]
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == '"':
            end = index
            closed = True
            break
    encoded = raw[start:end]
    if not closed and encoded.endswith("\\"):
        encoded = encoded[:-1]
    decoded = None
    for cut in range(len(encoded), max(-1, len(encoded) - 7), -1):
        try:
            decoded = json.loads('"' + encoded[:cut] + '"')
            break
        except json.JSONDecodeError:
            continue
    if isinstance(decoded, str) and decoded.startswith(already_emitted):
        return decoded
    return already_emitted


def _sse(event, payload):
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.post("/chat/stream")
async def chat_stream(request: ChatRequest):
    """Stream provider deltas, validate the final JSON, then send source metadata."""
    async def events():
        started = time.perf_counter()
        try:
            if embedding_client is None and request.mode not in KEYWORD_MODES:
                yield _sse("error", {"detail": "Embedding model is not ready."})
                return
            conversation_id = history_store.ensure_conversation(request.conversation_id, request.question)
            history = history_store.get_history(conversation_id)
            effective_question = rewrite_followup(get_llm_client(), request.question, history) if history else request.question
            applied_filters = request.filters.model_dump(exclude_none=True) if request.filters else {}
            retrieved = search_chunks(
                effective_question,
                request.top_k,
                embedding_client,
                mode=request.mode,
                filters=applied_filters,
            )
            context_rows, context_truncated = prepare_context(retrieved)
            threshold = ABSTENTION_THRESHOLDS.get(request.mode)
            top_score = finite_similarity(retrieved[0].get("similarity")) if retrieved else None
            abstention_enabled = chat_abstention_enabled()
            scoped_no_hit = _scoped_no_hit_answer(applied_filters, retrieved)
            threshold_rejected = bool(
                scoped_no_hit is None
                and abstention_enabled and threshold is not None
                and (top_score is None or top_score < threshold)
            )
            model_insufficient = None
            if scoped_no_hit is not None:
                answer = scoped_no_hit
                yield _sse("token", {"token": answer.answer})
            elif threshold_rejected:
                answer = ChatAnswer(
                    answer=SIMILARITY_THRESHOLD_ABSTENTION_MESSAGE,
                    citations=[], insufficient_evidence=True,
                )
                yield _sse("token", {"token": answer.answer})
            else:
                llm_client = get_llm_client()
                messages = build_prompt(effective_question, context_rows)
                raw = ""
                emitted = ""
                if hasattr(llm_client, "stream_complete"):
                    provider_stream = llm_client.stream_complete(messages)
                    try:
                        async for delta in provider_stream:
                            raw += delta
                            partial = _partial_json_answer(raw, emitted)
                            if len(partial) > len(emitted):
                                token = partial[len(emitted):]
                                emitted = partial
                                yield _sse("token", {"token": token})
                    finally:
                        close_stream = getattr(provider_stream, "aclose", None)
                        if close_stream is not None:
                            await close_stream()
                    try:
                        answer = parse_answer(raw)
                    except ValueError:
                        retry_messages = [
                            *messages,
                            {"role": "assistant", "content": raw},
                            {"role": "user", "content": (
                                "Your previous output was invalid. Return exactly one valid JSON object "
                                "with answer (string), citations (array of integers), and "
                                "insufficient_evidence (boolean). Do not add other keys."
                            )},
                        ]
                        retry_raw = await asyncio.to_thread(llm_client.complete, retry_messages)
                        answer = parse_answer(retry_raw)
                        yield _sse("reset", {"answer": answer.answer})
                        yield _sse("token", {"token": answer.answer})
                else:
                    answer = generate_answer(llm_client, effective_question, context_rows)
                    yield _sse("token", {"token": answer.answer})
                model_insufficient = answer.insufficient_evidence
                answer = guarded_answer(answer, len(context_rows))
            final = {
                "citations": answer.citations,
                "insufficient_evidence": answer.insufficient_evidence,
                "sources": public_sources(context_rows, request.mode),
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
                "config": {"mode": request.mode, "top_k": request.top_k,
                           "filters": applied_filters,
                           "provider": get_llm_provider_name(), "model": get_llm_model_name()},
                "conversation_id": conversation_id,
                "rewritten_query": effective_question if effective_question != request.question else None,
            }
            history_store.save_exchange(
                conversation_id, request.question, answer.answer, answer.citations,
                public_sources(context_rows, request.mode), int(final["latency_ms"]), request.mode,
                answer.insufficient_evidence, filters=applied_filters,
            )
            yield _sse("final", final)
        except LLMNotConfigured as exc:
            yield _sse("error", {"detail": str(exc)})
        except LLMError as exc:
            logger.exception("Chat streaming failed")
            yield _sse("error", {"detail": "Chat generation failed"})
        except Exception as exc:
            logger.exception("Chat stream request failed")
            yield _sse("error", {"detail": "Chat request failed"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def get_llm_model_name():
    if os.getenv("EIH_TEST_STUB_LLM", "0") == "1":
        return "test-stub"
    return os.getenv("LLM_MODEL", "gpt-4o-mini")


def get_llm_provider_name():
    if os.getenv("EIH_TEST_STUB_LLM", "0") == "1":
        return "test-stub"
    base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    return urlparse(base_url).hostname or "unknown"
