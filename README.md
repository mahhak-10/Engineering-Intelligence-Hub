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
```

## Run the backend and frontend locally

1. Configure `DATABASE_URL` in the root `.env` and install the Python dependencies with `python -m pip install -r requirements.txt`.
2. Apply the ordered SQL files in `database/migrations/`, including `20261106_001_web_mvp.sql` for uploads, page citations, and conversation latency.
3. Start FastAPI from the repository root: `uvicorn backend.main:app --reload --port 8000`.
4. In `frontend/`, copy `.env.example` to `.env.local` (the default API URL is `http://localhost:8000`), then run `npm ci` and `npm run dev`.
5. Open `http://localhost:3000`. Set `CORS_ORIGINS=http://localhost:3000` for the backend when using another frontend origin. Use the **Document library** link to upload PDF/TXT/MD files.

The chat page streams answer text, links numbered citations to full source chunks, and keeps a conversation history. Configure `LLM_API_KEY` (or `OPENAI_API_KEY`) and provider settings in the backend environment to enable answer generation. PDF support requires PyMuPDF, installed from `requirements.txt`.

## Tests

Run the offline backend unit suite with `.\scripts\test.ps1` (or `.\.venv310\Scripts\python.exe -m pytest`). Pytest is scoped to `tests/`; the database/API smoke check is separate and requires a running local backend: `.\scripts\test.ps1 -Live`.

## Answer evaluation

After committing the tree and configuring `JUDGE_MODEL` plus separate answer/judge input and output prices (`EVAL_ANSWER_INPUT_PRICE_PER_1K`, `EVAL_ANSWER_OUTPUT_PRICE_PER_1K`, `EVAL_JUDGE_INPUT_PRICE_PER_1K`, and `EVAL_JUDGE_OUTPUT_PRICE_PER_1K`), run `python -m evaluation.run_answer_eval`. It writes JSON and a 15-row human review CSV under ignored `evaluation/results/` and stores metrics in `eval_runs`. Costs are estimates from tokenizer counts and configured prices. A human must fill all four rating fields (`pass`/`fail`) before `python -m evaluation.score_human_review` can calculate judge-human agreement.

See [the Phase 1 evaluation pipeline guide](evaluation/PHASE1_PIPELINE.md) for retrieval/ablation scope, checkpoint resume rules, database writes, safe reruns, cleanup and validation limits.

## Known limitations

- Uploads and chat history require the additive `20261106_001_web_mvp.sql` migration to be applied to the target Supabase database.
- PDF indexing depends on PyMuPDF and supports text extraction; scanned/image-only PDFs need OCR, which is not included.
- The upload library has no user authentication or per-user ownership. Deletion is limited to rows created under the `uploads/` namespace.
- Rate limiting is process-local and is not a substitute for a shared production limiter.
- The answer-evaluation run and its 15 human reviews have not been completed here. Judge-human agreement and target performance remain unknown until the provider run and human review are done.
- Production deployment and the requested recorded demo are not included in the local MVP.
