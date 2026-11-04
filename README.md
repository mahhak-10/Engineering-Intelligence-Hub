# Engineering Intelligence Hub

An AI-powered engineering knowledge platform that uses
Retrieval-Augmented Generation (RAG) to help developers
understand documentation, source code, architecture,
and engineering incidents.

## Problem

Software projects contain large amounts of documentation,
source code, issues, and technical knowledge. Developers
often spend significant time searching through this
information.

Engineering Intelligence Hub provides a single AI-powered
interface for retrieving and understanding this knowledge.

## Planned Features

- Engineering document search
- AI-powered Q&A
- Source citations
- Repository/code understanding
- Debugging assistance
- Incident retrieval
- Architecture understanding

## Architecture

```text
Documents / Code / Issues
          |
          v
        Parse
          |
          v
        Chunk
          |
          v
       Embeddings
          |
          v
      Vector Database
          |
          v
     Hybrid Retrieval
          |
          v
          LLM
          |
          v
 Answer + Citations

## Run the backend and frontend locally

1. Configure `DATABASE_URL` in the root `.env` and install the Python dependencies listed by the project.
2. Start FastAPI from the repository root: `uvicorn backend.main:app --reload --port 8000`.
3. In `frontend/`, copy `.env.example` to `.env.local` (the default API URL is `http://localhost:8000`), then run `npm install` and `npm run dev`.
4. Open `http://localhost:3000`. Set `CORS_ORIGINS=http://localhost:3000` for the backend when using another frontend origin.

The chat page streams answer text and links numbered citations to full source chunks. Configure `LLM_API_KEY` (or `OPENAI_API_KEY`) and provider settings in the backend environment to enable answer generation.
