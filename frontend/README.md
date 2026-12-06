# Engineering Intelligence Hub frontend

## Run locally with the backend

1. Configure backend environment variables in the repository `.env`, including `DATABASE_URL`, `LLM_API_KEY`, and `CORS_ORIGINS=http://localhost:3000`.
2. Start the FastAPI service from the repository root:

```bash
python -m uvicorn backend.main:app --reload --port 8000
```

3. In `frontend/`, copy `.env.example` to `.env.local`, install dependencies, and start Next.js:

```bash
npm install
npm run dev
```

4. Open [http://localhost:3000](http://localhost:3000). CORS is restricted to origins listed in backend `CORS_ORIGINS`.

## Export trust boundary

Markdown answer exports preserve the answer's original Markdown and HTML-like
text for fidelity. Treat downloaded exports as untrusted content: a separate
Markdown viewer may interpret raw HTML or links differently from the
application's sanitized in-app renderer. Review exports before rendering them
in tools that execute or enable embedded HTML.
