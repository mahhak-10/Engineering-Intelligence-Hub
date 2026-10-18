
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from backend.embedding_client import EmbeddingClient
from backend.retrieval import search_chunks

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


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    match_count: int = Field(default=5, ge=1, le=20)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/search")
def search(request: SearchRequest):
    if embedding_client is None:
        raise HTTPException(
            status_code=503,
            detail="Embedding model is not ready.",
        )

    try:
        results = search_chunks(
            request.query,
            request.match_count,
            embedding_client,
        )

        return {
            "query": request.query,
            "count": len(results),
            "results": results,
        }

    except Exception as exc:
        logger.exception("Search failed")
        raise HTTPException(
            status_code=500,
            detail="Search failed. Check the backend terminal for details.",
        ) from exc
