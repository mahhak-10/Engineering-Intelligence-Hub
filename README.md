# Engineering Intelligence Hub

A local research prototype for searching engineering documentation, source code, and incident reports. The web app supports document uploads, search, and streamed answers with source citations. The isolated benchmark uses a frozen corpus and a separate PostgreSQL deployment.

The [invitation-only portfolio deployment runbook](deploy/demo/README.md) describes a separate stateless demo using three fictional passages. Its public-launch gates include Python security support and hosted memory validation.

## Architecture

```text
PDF / TXT / Markdown / source code
       -> parse and chunk -> embeddings -> PostgreSQL + pgvector
Next.js -> FastAPI -> retrieval -> ranked passages
                              -> optional chat provider -> answer and citations

Frozen benchmark -> isolated baseline and variant instances
                 -> verified reader snapshots -> per-question reports
```

## Run the backend and frontend locally

1. Install the Python dependencies with `python -m pip install -r requirements.txt`. Configure `DATABASE_URL` in the root `.env` for the app database and provide its trusted CA at `certs/supabase-ca.crt`. The app connection verifies the certificate and hostname and requires TLS 1.2 or newer.
2. Apply the ordered SQL files in `database/migrations/`, including `20261106_001_web_mvp.sql` for uploads, page citations, and conversation latency.
3. Start FastAPI from the repository root: `uvicorn backend.main:app --reload --port 8000`.
4. In `frontend/`, copy `.env.example` to `.env.local` (the default API URL is `http://localhost:8000`), then run `npm ci` and `npm run dev`.
5. Open `http://localhost:3000`. Set `CORS_ORIGINS=http://localhost:3000` for the backend when using another frontend origin. Use the **Document library** link to upload PDF/TXT/MD files.

The chat page streams answer text, links numbered citations to full source chunks, and keeps a conversation history. Configure `LLM_API_KEY` (or `OPENAI_API_KEY`) and provider settings in the backend environment to enable answer generation. PDF support requires PyMuPDF, installed from `requirements.txt`.

## Tests

Run the offline backend unit suite with `.\scripts\test.ps1` (or `.\.venv310\Scripts\python.exe -m pytest`). Pytest is scoped to `tests/`; the database/API smoke check is separate and requires a running local backend: `.\scripts\test.ps1 -Live`.

## Benchmark results

The isolated benchmark verified **28 retrieval runs and 1,260 question evaluations**. The original vector baseline at k=10, cap 2 had the highest measured source recall at **77.27%**. The best five-result configuration used vector retrieval, 500-token chunks, 50-token overlap, headers on and cap 1. It reached **87.88% Hit@5**, exceeding the 80% target. Full multi-source coverage reached at most 1 of 11 questions. [All results, methodology, and offline reproduction](evaluation/summaries/isolated_retrieval_release.md)

## Zero-cost answer evaluation

Complete the existing `author.json` with cited answers or abstentions, then have a reviewer fill `reviewer.json` against the supplied reference answers. The packets are under `%LOCALAPPDATA%\EIH\isolated-evaluation\results\eb1d93446823cf34\manual-answer-review`. Manual ratings and the original model answer targets remain unmeasured. [Packet workflow](evaluation/summaries/isolated_retrieval_release.md#zero-cost-manual-answer-workflow)

## Release scope and limitations

- Use the app on loopback with trusted data. Public deployment requires authentication, per-user document and conversation authorization, and shared rate limiting. The current limiter is process-local.
- Uploads and conversation history require the additive `20261106_001_web_mvp.sql` migration. PDF indexing extracts text with PyMuPDF. Scanned PDFs require external OCR.
- The isolated benchmark uses its own database and credentials. The historical Phase 1 runner has different database behavior. [Verified isolated workflow and historical runbook](evaluation/PHASE1_PIPELINE.md)
