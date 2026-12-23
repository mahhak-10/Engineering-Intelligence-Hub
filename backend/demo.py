"""Small hosted API for the reviewed synthetic portfolio passages only."""
import asyncio
import csv
import hmac
import os
import time
from contextlib import aclosing, asynccontextmanager, closing
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.chat import (OpenAICompatibleClient, _partial_json_answer, _sse, build_prompt,
                          guarded_answer, parse_answer, public_sources)
from backend.db import _create_connection
from backend.embedding_client import EmbeddingClient
from deploy.demo.assets import assets


BODY_LIMIT = 4096
PASSAGES = Path(__file__).resolve().parents[1] / "deploy/demo/passages.csv"


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=600)


def database(*, reserve=False):
    url = os.environ["DEMO_DATABASE_URL"]
    parsed = urlsplit(url)
    if (parsed.scheme != "postgresql" or not parsed.hostname or not parsed.password
            or unquote(parsed.username or "") != "eih_demo_reader" or parsed.path != "/eih_portfolio"
            or parsed.query or parsed.fragment or not os.environ.get("EIH_DB_CA_PATH")):
        raise RuntimeError("Invalid portfolio database target")
    with closing(_create_connection(url)) as conn, closing(conn.cursor()) as cur:
        cur.execute("SET LOCAL statement_timeout = '3s'")
        cur.execute("""
            SELECT current_database(), session_user, current_user,
                   NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                        OR EXISTS (SELECT FROM pg_catalog.pg_auth_members WHERE member = r.oid)
                        OR has_database_privilege(current_database(), 'CREATE,TEMP')
                        OR has_schema_privilege('portfolio', 'CREATE')
                        OR has_table_privilege('portfolio.passages', 'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
                        OR has_any_column_privilege('portfolio.passages', 'INSERT,UPDATE,REFERENCES')
                        OR has_table_privilege('portfolio.budget', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
                        OR has_any_column_privilege('portfolio.budget', 'SELECT,INSERT,UPDATE,REFERENCES'))
            FROM pg_catalog.pg_roles r WHERE rolname = current_user
        """)
        if tuple(cur.fetchone()) != ("eih_portfolio", "eih_demo_reader", "eih_demo_reader", True):
            raise RuntimeError("Unexpected portfolio database identity")
        if reserve:
            cur.execute("SELECT portfolio.reserve()")
            granted = cur.fetchone()[0] is True
            conn.commit()
            return granted
        cur.execute("SELECT source, body FROM portfolio.passages ORDER BY source LIMIT 4")
        rows = [tuple(row) for row in cur.fetchall()]
        with PASSAGES.open(encoding="utf-8", newline="") as data:
            approved = sorted((r["source"], r["text"]) for r in csv.DictReader(data))
        if rows != approved:
            raise RuntimeError("Unexpected portfolio corpus")
        return rows


@asynccontextmanager
async def lifespan(app):
    if (os.getenv("EIH_DEMO_MODE") != "1" or os.getenv("PYTHON_DOTENV_DISABLED") != "1"
            or os.getenv("EIH_STAGING_MODE") == "1"
            or len(os.environ.get("DEMO_BACKEND_TOKEN", "")) < 32):
        raise RuntimeError("Incomplete demo isolation configuration")
    assets()
    try:
        rows = database()
    except Exception:
        raise RuntimeError("Portfolio database validation failed") from None
    app.state.llm = OpenAICompatibleClient(demo=True)
    app.state.encoder = EmbeddingClient(cache_enabled=False, cpu_threads=1)
    app.state.rows = rows
    app.state.vectors = np.asarray(app.state.encoder.embed([text for _, text in rows]))
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class DemoGate:
    """One in-flight request per worker, including body reads and streaming."""
    def __init__(self, app):
        self.app = app
        self.busy = False

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/health":
            return await self.app(scope, receive, send)
        request = Request(scope)
        token = os.getenv("DEMO_BACKEND_TOKEN", "").encode()
        if len(token) < 32 or not hmac.compare_digest(
            request.headers.get("authorization", "").encode(), b"Bearer " + token
        ):
            response = JSONResponse({"detail": "Unauthorized"}, status_code=401)
        elif (scope["method"], scope["path"]) != ("POST", "/chat/stream"):
            response = JSONResponse({"detail": "Unavailable"}, status_code=404)
        elif self.busy:
            response = JSONResponse({"detail": "Busy"}, status_code=429,
                                    headers={"X-EIH-Demo-Limit": "busy"})
        else:
            self.busy = True
            try:
                return await self.app(scope, receive, send)
            finally:
                self.busy = False
        await response(scope, receive, send)


app.add_middleware(DemoGate)


@app.get("/health")
def health():
    return {"status": "ok"}


async def question_body(request):
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415)
    body = bytearray()
    async for block in request.stream():
        if len(body) + len(block) > BODY_LIMIT:
            raise HTTPException(413)
        body.extend(block)
    try:
        return Question.model_validate_json(bytes(body)).question
    except ValidationError:
        raise HTTPException(422, "Invalid question") from None


@app.post("/chat/stream")
async def chat(request: Request):
    try:
        question = await asyncio.wait_for(question_body(request), timeout=5)
    except asyncio.TimeoutError:
        raise HTTPException(408) from None
    try:
        granted = await asyncio.to_thread(database, reserve=True)
    except Exception:
        raise HTTPException(503, "Demo budget unavailable") from None
    if not granted:
        raise HTTPException(429, "Demo request allowance exhausted",
                            headers={"X-EIH-Demo-Limit": "quota"})

    async def events():
        started = time.monotonic()
        try:
            vector = app.state.encoder.embed([question])[0]
            scores = app.state.vectors @ vector
            rows = []
            for i in np.argsort(-scores)[:2]:
                path, text = app.state.rows[i]
                rows.append(dict(chunk_id=path, source_path=path, text=text, similarity=float(scores[i])))
            messages = build_prompt(question, rows)
            if sum(len(m["content"].encode()) for m in messages) > 4096:
                raise ValueError("Demo input budget exceeded")
            raw = emitted = ""
            yield ": connected\n\n"
            async with aclosing(app.state.llm.stream_complete(messages)) as stream:
                async for delta in stream:
                    raw += delta
                    if len(raw) > 8192:
                        raise ValueError("Demo output budget exceeded")
                    partial = _partial_json_answer(raw, emitted)
                    if partial != emitted:
                        yield _sse("token", {"token": partial[len(emitted):]})
                        emitted = partial
            answer = guarded_answer(parse_answer(raw), len(rows))
            yield _sse("reset", {"answer": answer.answer})
            yield _sse("final", {
                "citations": answer.citations, "insufficient_evidence": answer.insufficient_evidence,
                "sources": public_sources(rows, "vector"), "context_truncated": False,
                "latency_ms": (time.monotonic() - started) * 1000, "conversation_id": str(uuid4()),
                "config": {"mode": "vector", "top_k": 2, "model": app.state.llm.model_name},
            })
        except Exception:
            yield _sse("error", {"detail": "Demo generation unavailable"})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})
