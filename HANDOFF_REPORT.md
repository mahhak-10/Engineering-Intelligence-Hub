# Engineering Intelligence Hub — Project Handoff Report

**Prepared:** 2026-11-04 (Asia/Calcutta)  
**Workspace:** `C:\Projects\engineering-intelligence-hub`  
**Implementation branch/HEAD:** `main` / `cb7e4eae2fbfdcea8c856170b1d53d9270c52a7c`  
**Git state:** Phase 1/2 implementation is committed; this handoff report is committed separately.  
**Purpose:** Give another AI enough verified context to continue without treating unfinished code or stale benchmark artifacts as completed results.

---

## 1. Project summary

This is a read-only RAG assistant for engineering teams. It indexes documents, source code, issues, and incidents; retrieves chunks; and returns answers with source citations. It must never modify a user repository or execute uploaded/cloned code.

- Backend: FastAPI, hand-written retrieval/chat pipeline (no LangChain).
- Data: Supabase Postgres + pgvector; vectors, full-text search, metadata, chat/eval records.
- Embeddings: local `BAAI/bge-small-en-v1.5` ONNX, 384 dimensions.
- Frontend: Next.js + Tailwind.
- Python environment: `.venv310\Scripts\python.exe` on Windows.
- Baseline tag `v0.0.2`: `c190a50` (must remain reproducible).

## 2. Current repository state

The latest implementation commits are:

```text
cb7e4ea Add provider streaming and backend data model
c8b0dd5 Add retrieval variants and isolated ablation harness
c2645ae Make tests offline and document configuration
 e2e601a Add Next.js chat interface
 385996f Add cited chat API and request limits
 26be463 Add keyword retrieval and evaluation modes
 08fc25a Add Day 9 retrieval experiments
 c190a50 (tag: v0.0.2) Finalize Day 8 retrieval baseline v0.0.2
```

Git staging initially failed under the normal sandbox with `Permission denied` on `.git/index.lock`. After the user explicitly requested commits, elevated Git access succeeded. Phase 1 and Phase 2 implementation changes are committed in the hashes above. The report itself is committed separately.

The original `.env` was not opened or printed. Secrets must remain in environment variables/local `.env` and must not be pasted into chat or committed.

## 3. Phase 0 status

### Completed/verified before this handoff

- P0.2 test hygiene was committed in `c2645ae`: pytest discovery is restricted to `tests/`; local tokenizer data is present; `scripts/test.ps1` and `TESTING.md` were added.
- Plain pytest passed on the committed Phase 0 tree (36 tests at that checkpoint).
- User reported the tree was clean after the four commits above; the agent independently verified HEAD and clean status before starting Phase 1.

### Not complete

- P0.1 Day 11 and held-out results have **not** been freshly produced on the committed tree.
- The first attempted Day 11 rerun resumed old progress files from Oct 23. Those files already contained all questions, so output metadata carried the new commit but retrieval data was stale. Those results are invalid for the new commit and must not be reported.
- A fresh attempt failed connecting to the configured Supabase database. A read-only `SELECT 1` also failed with a pooler `ENOTFOUND / tenant-user not found` error. The user previously said they would fix the local connection, but the latest check still failed.
- P0.3 five-question real-provider `/chat` review has not been done. It needs a human-provided provider key in local `.env`; the key must not be requested in chat.
- `v0.0.3` was not tagged. Do not tag until P0.3 passes and the other checkpoint requirements are satisfied.

## 4. Phase 1 implementation (committed; benchmark results pending)

### P1.1 Keyword retrieval

Files changed/added:

- `backend/retrieval.py`
- `backend/main.py` (experimental modes are accepted by the API)
- `frontend/app/page.tsx`, `frontend/lib/api.ts` (mode selector/types)
- `evaluation/diagnose_keyword.py`
- `evaluation/run_eval.py`
- `evaluation/compare_variant_runs.py`
- `evaluation/corrections_v0.1.json`
- `tests/test_keyword_retrieval.py`

New modes are `keyword_or`, `keyword_identifier`, and `keyword_combined`. Existing `keyword` was retained. Hybrid has configurable simple/legacy text mode, vector/keyword RRF weights, and `rrf_k` (CLI supports 20 or 60). Evaluation checkpoints now validate commit, question/corpus hashes, mode/config, schema, and model before resuming; the evaluator refuses to run on a dirty Git tree.

The corrections file is separate from frozen `evaluation/questions.json`. It records audited q007/q010 Axios source-path corrections, and leaves q026 unresolved rather than inventing a correction. The evaluator can report original and corrected metrics from the same retrieval rows. The frozen 45-question set was not edited.

`evaluation/diagnose_keyword.py` prints each question's matched-row count for current legacy keyword behavior and counts questions with 0–2 matches. It has **not** been run successfully because the DB is unavailable. No variant metrics, per-question flips, RRF comparison, or corrected metrics have been produced.

### P1.2 Ablation harness

Files changed/added:

- `backend/ingest/token_utils.py`
- `scripts/build_chunks.py`, `scripts/reindex.py`
- `evaluation/ablation_plan.json`, `evaluation/run_ablation.py`
- `database/README.md`
- `database/migrations/20261104_002_create_eval_runs.sql`
- `.gitignore`

The chunk builder accepts chunk size, overlap, and header-prefix settings. Ablation variants use schema names matching `abl_<8 hex>` and copy `public.chunks` into isolated schemas; evaluation writes JSON and can append metrics/per-question results to `public.eval_runs`. Cleanup requires an explicit schema name. The local embedding cache is keyed by model and exact text. The `--dry-run` listed 18 variants.

A local chunker smoke run for 300-token chunks/50 overlap/header on generated 489 chunks, average 285.61 tokens, maximum 300, and zero chunks over 300 tokens. This is a chunker smoke check only; it is **not** an ablation retrieval result. No isolated DB schema was created; no ablation table, best setting, or selected production config exists. Do not promote anything to live chunks.

## 5. Phase 2 implementation (committed; live verification pending)

### P2.1 Streaming

Files changed:

- `backend/chat.py`, `backend/main.py`
- `frontend/lib/api.ts`

`/chat/stream` now uses provider-native OpenAI-compatible SSE deltas, incrementally extracts answer text, validates the final JSON, retries malformed JSON once, then emits a final event with citation/source/abstention/latency metadata. The provider stream is closed in a `finally` block so cancellation/disconnect cancellation can close the upstream response. Non-streaming `/chat` remains.

This has not been verified end-to-end against a live API/provider. The local Windows Python async event-loop sanity check (`asyncio.run(asyncio.sleep(0))`) hung in this execution environment, so direct async route/cancel tests were removed rather than left hanging. Existing `scripts/http_integration_check.py` checks SSE token/final event order when run against a live server, but it was not run here. Cancellation/disconnect still need an actual integration test.

### P2.2 Abstention

Files changed/added:

- `evaluation/heldout_abstention_v0.2.json`
- `evaluation/heldout_abstention_v0.2_proposals.json`
- `evaluation/run_heldout_abstention.py`

The user explicitly approved two proposed in-domain unanswerable questions. They were added to the separate v0.2 file: 32 total (20 answerable/12 unanswerable). v0.1 remains unchanged. Runner has an optional `--include-model` path to report threshold-only, model-only, and combined decision counts without storing generated answer text. The runner is set to require at least 12 unanswerables and a clean Git tree.

No held-out v0.2 eval has been run. Do not tune thresholds on this held-out set. Run the final model-included set once, after database connectivity and commits are settled. The abstention runtime flag remains off by default.

### P2.3 Safety/reliability

- Existing rate limits, request-size limits, whole-chunk context cap, strict JSON validation/retry, timeouts, and citation guard remain in place.
- Three prompt-injection variants were added to tests: instruction override, fake citation, and exfiltration request.
- Live tests were not run.

### P2.4 Data model

Added `database/migrations/20261022_001_create_core_data_model.sql` for `documents`, `chunks`, `conversations`, and `messages`; `eval_runs` is in the other migration. Migrations are committed but were not applied to Supabase. Validate migration ordering and compatibility against the actual database before applying.

## 6. Verified commands and outputs

Latest local checks before the implementation commits:

```powershell
.\.venv310\Scripts\python.exe -m pytest -q
```

```text
50 passed in 1.20s
```

Python compilation succeeded for changed backend, evaluation, script, and test modules. `git diff --check` found no whitespace errors; Git printed line-ending conversion warnings. An ignored `pyreadline3` `Console.__del__` Windows shutdown error sometimes appears after pytest has already reported success.

```powershell
.\.venv310\Scripts\python.exe -m evaluation.run_ablation --dry-run
```

```text
Planned variants: 18
```

The fresh DB smoke check did not pass:

```powershell
.\.venv310\Scripts\python.exe -c "from backend.db import get_connection; c=get_connection(); q=c.cursor(); q.execute('select 1'); print(q.fetchone()[0])"
```

```text
DatabaseError: (ENOTFOUND) tenant/user not found
```

## 7. Implementation commits

The implementation is committed in two groups. No release tags were created because the required database and live-provider checks are incomplete.

```text
c8b0dd5 Add retrieval variants and isolated ablation harness
cb7e4ea Add provider streaming and backend data model
```

The handoff report is committed separately after those implementation commits. Verify `git status --short` is clean; evaluators intentionally refuse dirty trees.

## 8. Safe continuation checklist

1. Restore/verify a valid `DATABASE_URL` in local `.env`. Keep its value private. Confirm with read-only `SELECT 1`.
2. Implementation commits already exist. Rerun unit tests on the clean committed tree.
3. Apply reviewed additive migrations to the intended Supabase database; verify required table/column/index existence. Do not overwrite or truncate `public.chunks`.
4. Run the 45-question keyword match diagnostic and report all 45 row counts plus number of questions with 0–2 hits.
5. On the same clean commit/corpus, run vector, hybrid, legacy keyword, and all new keyword modes at the same top-k/source cap. Compare hit@1/3/5, MRR, per-question flips, and the audited identifier/error-string questions.
6. Test hybrid with the best keyword leg at vector weight 1.0, keyword weights 0.5 and 0.25, and `rrf_k` 20/60. Do not change defaults for a gain smaller than about two of 33 answerable questions.
7. Use `compare_variant_runs.py` to produce paired comparisons and original/corrected-label metrics. Record commit/config/chunk count/model/timestamp in every JSON.
8. Run the 18 ablations with a `--best-mode` chosen from actual P1.1 results. Keep every variant in `abl_<hash>` schemas and results in JSON plus `eval_runs`. Record the requested summary table and flag changes under 1–2 of 33 as not significant.
9. Choose a retrieval config only after results exist. Record it separately and follow `database/README.md` to create a new versioned table; preserve `public.chunks`/v0.0.2 for reproducibility.
10. Run the reviewed held-out v0.2 threshold/model/combined evaluation once with `--include-model`. Keep the abstention flag off unless the plan target is met.
11. Complete five live `/chat` provider checks and verify each citation-to-chunk mapping. Test streaming order, cancel, and disconnect against a running server/provider.
12. Review all reports, commit evaluation summaries, then tag checkpoints only after their criteria pass. Never invent scores or describe the system as hallucination-free.

## 9. Key safeguards for the next AI

- Preserve the frozen 45-question eval file. Put label corrections only in `evaluation/corrections_v0.1.json` and report both metric sets.
- Run evals only on clean committed trees. Ignore stale progress files unless their provenance matches commit, corpus, question set, mode, and config.
- Never store secrets in the report or Git; do not read/print `.env` values.
- Use isolated schemas for ablations. Do not write variant chunks into live `public.chunks`.
- Retrieved text is untrusted data. Keep context bounded and logs free of document contents.
- Do not claim a result until an actual command produced it; preserve output/error evidence.
- Phase 1/2 implementation and this report are committed. No Phase 1/2 tags were created; benchmark and live-provider criteria remain outstanding.
