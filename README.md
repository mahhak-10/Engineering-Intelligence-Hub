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
     Vector Retrieval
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

The [verified isolated baseline](evaluation/summaries/isolated_baseline_2fc9e29.md) reached 87.88% Hit@10 with vector retrieval and a two-chunk source cap. The [seven probes](evaluation/summaries/isolated_readonly_probes_2fc9e29.md) found that a one-chunk cap improves coverage at k=5. Among the [saved rechunked reports](evaluation/summaries/isolated_variants_c1c7d18.md), vector at k=5 with 500-token chunks, 50-token overlap, headers on and cap 1 matched the baseline hit rate. All 18 variant schemas passed reader verification. Five evaluation reports and manual answer ratings are still outstanding.

Answer evaluation uses the verified isolated frozen benchmark. Run a budget preview with `python -m evaluation.run_answer_eval --budget-preview --isolated-evaluation --frozen-benchmark --publication-sha256 <digest> --output-dir <fresh-external-folder>`. Review its approval digest before configuring a dedicated `EIH_ANSWER_API_KEY` and running the same command with `--approve-run-sha256 <digest>` in place of `--budget-preview`. Results and the 15-row human review CSV are saved in that folder. A human must fill all four rating fields (`pass`/`fail`) before `python -m evaluation.score_human_review` can calculate judge-human agreement.

See [the Phase 1 evaluation pipeline guide](evaluation/PHASE1_PIPELINE.md) for retrieval/ablation scope, checkpoint resume rules, database writes, safe reruns, cleanup and validation limits.

## Known limitations

- Uploads and chat history require the additive `20261106_001_web_mvp.sql` migration to be applied to the target Supabase database.
- PDF indexing depends on PyMuPDF and supports text extraction; scanned/image-only PDFs need OCR, which is not included.
- The upload library has no user authentication or per-user ownership. Deletion is limited to rows created under the `uploads/` namespace.
- Rate limiting is process-local and is not a substitute for a shared production limiter.
- Answer-quality scores and judge-human agreement are pending. The local review can measure correctness, grounding, citations and abstention without provider charges.
- Production deployment and the requested recorded demo are not included in the local MVP.
