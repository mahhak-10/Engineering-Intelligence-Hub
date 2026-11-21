# Phase 1 evaluation pipeline

Phase 1 runs the frozen retrieval benchmark (45 questions: 33 answerable and 12 unanswerable), compares vector, keyword and hybrid modes, then evaluates 18 isolated chunk/retrieval variants. The production default remains vector retrieval.

## What writes data

- `evaluation.run_eval` reads questions/corpus and the selected database chunks, and writes JSON/Markdown plus resumable progress files under ignored `evaluation/results/`. Its retrieval queries are read-only.
- `evaluation.run_ablation --run` builds chunk files, creates one `abl_<8-hex>` schema per variant, inserts that variant's chunks and identity metadata, runs evaluation, and appends completed results to shared `public.eval_runs`. `store_eval_run` uses INSERT only; it does not replace or truncate prior evaluation history. Additional provenance is stored in the existing `config` JSON field (commit, schema, variant, model, fingerprints and timestamp); no database migration is implied.
- The preflight SQL in `scripts/run_phase1.ps1` is read-only and requires both `public.chunks` and `public.chunks_backup_20261106` to have exactly 641 rows.
- `--cleanup-schema abl_<8-hex> --confirm-cleanup` explicitly drops only the exact named ablation schema with CASCADE, after verifying it exists. Check the schema and its saved report first. Cleanup is never automatic.

## Run requirements and order

Use the repo's `.venv310` Python and install `requirements.txt`. The frontend checks additionally require Node dependencies installed with `npm ci` in `frontend/`. Configure database credentials in the local environment; never put secrets in reports. From a clean committed tree run:

```powershell
.\.venv310\Scripts\python.exe -m pytest -q
cd frontend; npx tsc --noEmit; npm run lint; npm run test:e2e
cd ..
.\scripts\run_phase1.ps1
```

The runner saves `status.json` before it begins and updates it after each stage. Its run directory includes UTC milliseconds and a UUID suffix. Subprocesses have bounded timeouts; timeout termination is scoped to the process tree launched for that command. A dirty tree is still a hard stop for evaluation; the runner never commits, stashes or cleans changes. Dependency, test and frontend check results are recorded there. A database preflight failure means the configured database could not be reached or either protected table failed the 641-row integrity check. It stops before retrieval and ablation writes. The status artifact records the failure and output paths.

## Checkpoint resume

Progress files are named with a SHA-256-derived identity over mode, source cap, commit, question and corpus fingerprints, top-k, schema, run label, embedding model, hybrid parameters, corrections and chunk config. On restart, the evaluator resumes only if metadata is identical, saved records have the expected structure/types, and IDs exactly match a prefix of the frozen question list. Invalid, corrupt or unreadable checkpoints are logged and ignored; a fresh run starts. Valid checkpoints are retained after success to preserve auditability/resumability.

## Safe ablation reruns

The 18 variants cover chunk size (300/500/800), overlap (0/50/100), header prefix (on/off), top-k (3/5/8), per-source cap (none/1/2), plus vector 500/no-header, keyword-only, hybrid and hybrid-with-header comparisons. An existing deterministic `abl_<hash>` schema is never overwritten. Schema identity includes the built corpus fingerprint. Each new schema stores a small identity row alongside its chunks; reuse verifies that row, the actual chunk count, and the ordered chunk IDs/content hashes before checking the report. If the completed report exactly matches commit, config, schema, embedding model, corrections, question fingerprint and corpus fingerprint, the saved report is reused without another `public.eval_runs` insert. Otherwise the harness refuses the collision and leaves the schema intact; inspect its invocation record and report before deciding whether to recover or clean it. Per invocation, `evaluation/results/ablations/<run-id>/invocation.json` records completed variants, schemas created, and failure details. `evaluation/summaries/ablation_runs.jsonl` receives one row immediately after each completed variant, so earlier metrics survive a later failure. Reports are loaded from an exact expected filename in a unique invocation directory; `.progress.json` files are not candidates. A report must contain all 45 questions and match the commit, mode, label, schema, top-k, source cap, hybrid leg and available fingerprints before the `public.eval_runs` INSERT occurs.

Automated tests cover checkpoint validation, report validation/selection, schema name safety, schema collision detection, and write ordering using mocks. They do not connect to Supabase, prove provider behavior, run live retrieval metrics, execute full ablations, or validate deployment configuration. E2E browser tests mock the API and do not exercise a live LLM.
